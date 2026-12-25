"""Yol kuralları (SIRA5P). Windows değerleri bugünkü kodla birebir aynıdır; Mac değerleri
yalnız `tur() == "mac"` iken devreye girer."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Mapping, Optional

from src.plat import tur

_PROJE_KOK = Path(__file__).resolve().parents[2]


def _ev() -> Path:
    """Kullanıcı ev klasörü (testler monkeypatch eder; Mac dalı kullanır)."""
    return Path.home()


def proje_koku() -> Path:
    """Kaynak ağacının (ya da paketli uygulamanın) kök klasörü."""
    return _PROJE_KOK


def kaynak_yolu(*parcalar: str) -> Path:
    """Proje köküne göre kaynak yolu (ör. tessdata klasörü)."""
    return _PROJE_KOK.joinpath(*parcalar)


def mac_veri_dizini() -> Path:
    """Mac'te kullanıcı verisi: ~/Library/Application Support/EKLE."""
    return _ev() / "Library" / "Application Support" / "EKLE"


def _donmus(donmus: Optional[bool]) -> bool:
    """Paketli (PyInstaller) sürümde mi çalışıyoruz? `donmus` verilirse o geçerlidir."""
    return bool(getattr(sys, "frozen", False)) if donmus is None else bool(donmus)


def gunluk_dizini(donmus: Optional[bool] = None) -> Path:
    """Günlük klasörü: kaynaktan çalışırken proje `logs`, paketliyken kullanıcı profili."""
    if not _donmus(donmus):
        return _PROJE_KOK / "logs"
    if tur() == "mac":
        return _ev() / "Library" / "Logs" / "EKLE"
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "EKLE" / "logs"   # AYNEN logging_setup.py:19


def donmus_perf_dosyasi(gunluk: Path) -> Path:
    """Paketli sürümde performans ölçüm dosyası (Mac: Application Support/EKLE/perf.json)."""
    if tur() == "mac":
        return mac_veri_dizini() / "perf.json"
    return gunluk.parent / "perf.json"                                         # AYNEN sysinfo.py:343


def onay_dizini() -> Path:
    """MCP yazma onay kayıtlarının klasörü."""
    if tur() == "mac":
        return mac_veri_dizini() / "mcp_onay"
    taban = os.environ.get("LOCALAPPDATA") or str(Path.home())                  # AYNEN onay.py:87-88
    return Path(taban) / "EKLE" / "mcp_onay"


def ayar_dizini() -> Path:
    """SIRA5A ayarlar.json klasörü (Windows: %LOCALAPPDATA%\\EKLE, Mac: Application Support/EKLE)."""
    if tur() == "mac":
        return mac_veri_dizini()
    return Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")) / "EKLE"


MCP_EXE_ADI = "EKLE-mcp.exe"            # = kayit.EXE_ADI (Windows, KUSUR-50)
MASAUSTU_EXE_ADI = "EKLE.exe"
MAC_UYGULAMA = Path("/Applications/EKLE.app")
MAC_CALISTIRILABILIR = MAC_UYGULAMA / "Contents" / "MacOS" / "EKLE"


def kurulum_mcp_yolu(yerel_veri: Optional[str] = None) -> Path:
    """Kurulu MCP giriş dosyasının sabit yolu (Mac: uygulama içindeki tek ikili)."""
    if tur() == "mac":
        return MAC_CALISTIRILABILIR           # Mac: tek ikili, `--mcp` ile çalışır
    kok = yerel_veri or os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")  # AYNEN kayit.py:31
    return Path(kok) / "Programs" / "EKLE" / MCP_EXE_ADI


def donmus_mcp_komutu(calistirilabilir: str) -> str:
    """Paketli sürümde MCP komutu: Windows'ta ana exe'nin yanındaki EKLE-mcp.exe."""
    if tur() == "mac":
        return str(calistirilabilir)
    return str(Path(calistirilabilir).with_name(MCP_EXE_ADI))                  # AYNEN kayit.py:38


def donmus_masaustu_komutu(calistirilabilir: str) -> str:
    """Masaüstü (onay penceresi) komutu: Windows'ta EKLE.exe; SIRA5 S2 kullanacak."""
    if tur() == "mac":
        return str(calistirilabilir)
    return str(Path(calistirilabilir).with_name(MASAUSTU_EXE_ADI))


ISTEMCI_TABANLARI = ("UYGULAMA_VERISI", "EV")


def istemci_tabani(taban: str, ortam: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """Yapay zekâ uygulaması ayar dosyalarının taban klasörü; ortamda yoksa None."""
    if taban not in ISTEMCI_TABANLARI:
        raise ValueError(f"Bilinmeyen taban: {taban!r}")
    ortam = os.environ if ortam is None else ortam
    if tur() == "mac":
        ev = ortam.get("HOME") or ""
        if not ev:
            return None
        return Path(ev) / "Library" / "Application Support" if taban == "UYGULAMA_VERISI" else Path(ev)
    deger = ortam.get("APPDATA" if taban == "UYGULAMA_VERISI" else "USERPROFILE") or ""
    return Path(deger) if deger else None


def msix_roaming_klasoru(paket_oneki: str, goreli: tuple,
                         ortam: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """Microsoft Store (MSIX) kurulumunun sanal Roaming klasörü (S3a bulgusu).

    MSIX uygulamaların %APPDATA% yazmaları `%LOCALAPPDATA%/Packages/<paket>/LocalCache/Roaming`
    altına yönlendirilir; klasik %APPDATA% yoluna yazılan ayar bu uygulamalarca OKUNMAZ.
    Windows dışında ya da paket yoksa None (klasik yol geçerli)."""
    if tur() != "windows":
        return None
    ortam = os.environ if ortam is None else ortam
    taban = ortam.get("LOCALAPPDATA") or ""
    if not taban:
        return None
    try:
        adaylar = sorted(p for p in (Path(taban) / "Packages").glob(paket_oneki + "*") if p.is_dir())
    except OSError:
        return None
    for paket in adaylar:
        roaming = paket / "LocalCache" / "Roaming"
        if roaming.is_dir():
            return roaming.joinpath(*goreli)
    return None


TESSERACT_WINDOWS = r"C:\Program Files\Tesseract-OCR\tesseract.exe"   # AYNEN client_folder_indexer.py:37
_MAC_TESSERACT_ADAYLARI = ("/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract")


def tesseract_yolu() -> str:
    """Tesseract OCR ikilisinin yolu (Mac: paket içi → PATH → Homebrew sırasıyla)."""
    if tur() != "mac":
        return TESSERACT_WINDOWS
    adaylar: list[str] = []
    if getattr(sys, "frozen", False):          # EKLE.app/Contents/MacOS/EKLE → Contents/Resources/bin/tesseract
        adaylar.append(str(Path(sys.executable).resolve().parent.parent / "Resources" / "bin" / "tesseract"))
    bulunan = shutil.which("tesseract")
    if bulunan:
        adaylar.append(bulunan)
    adaylar.extend(_MAC_TESSERACT_ADAYLARI)
    for aday in adaylar:
        if Path(aday).is_file():
            return aday
    return _MAC_TESSERACT_ADAYLARI[0]           # yoksa OCR kapalı kalır (tesseract_available False)


def claude_ikili_adaylari() -> list[Path]:
    """Mac: ``claude`` komutunun PATH dışında aranacağı yollar. Finder'dan açılan uygulamanın PATH'i yalnız
    sistem klasörleridir; kurulu komut ``which`` ile görünmez. Diğer platformlarda boş."""
    if tur() != "mac":
        return []
    ev = _ev()
    return [ev / ".local" / "bin" / "claude", ev / ".claude" / "local" / "claude",
            Path("/opt/homebrew/bin/claude"), Path("/usr/local/bin/claude"), ev / ".npm-global" / "bin" / "claude"]


def gecici_uygulama_konumu(calistirilabilir: str, donmus: Optional[bool] = None) -> bool:
    """Mac: uygulama disk görüntüsünden ya da App Translocation kopyasından mı çalışıyor? Bu yollar kalıcı
    değildir; başka uygulamanın ayarına yazılırsa bağlantı sonra kopar."""
    if tur() != "mac" or not _donmus(donmus):
        return False
    yol = str(calistirilabilir).replace("\\", "/")
    return "/AppTranslocation/" in yol or yol.startswith("/Volumes/EKLE ")      # DMG birim adı: "EKLE <sürüm>"


def ollama_ikili_adaylari() -> list[Path]:
    """Ollama ikilisinin aranacağı yollar (Aşama 3'te kullanılacak)."""
    if tur() == "mac":
        return [Path("/Applications/Ollama.app/Contents/Resources/ollama"),
                _ev() / "Applications" / "Ollama.app" / "Contents" / "Resources" / "ollama",
                Path("/opt/homebrew/bin/ollama"), Path("/usr/local/bin/ollama")]
    kok = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return [Path(kok) / "Programs" / "Ollama" / "ollama.exe"]


OLLAMA_INDIRME_ADRESI = "https://ollama.com/download/mac"


def ollama_kurulu_mu() -> bool:
    """Ollama ikilisi bilinen yollardan birinde var mı?"""
    return any(p.is_file() for p in ollama_ikili_adaylari())


_WINDOWS_SISTEM_DEGISKENLERI = ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)",
                                "ProgramW6432", "CommonProgramFiles", "CommonProgramFiles(x86)",
                                "ProgramData")                          # AYNEN araclar.py:57-59
# /private/var/folders (geçici klasör, testler) YASAK DEĞİL; bu yüzden /var ve /private/var listede yok.
_MAC_SISTEM_KOKLERI = ("/System", "/Library", "/usr", "/bin", "/sbin", "/etc", "/private/etc",
                       "/private/var/db", "/private/var/root", "/Applications", "/cores", "/dev")


def yasak_sistem_kokleri(ortam: Optional[Mapping[str, str]] = None) -> list[Path]:
    """Her koşulda yasak sistem kökleri (Windows: ortam değişkenleri; Mac: UNIX kökleri + veri dizini)."""
    if tur() == "mac":
        return [Path(k) for k in _MAC_SISTEM_KOKLERI] + [mac_veri_dizini()]
    ortam = os.environ if ortam is None else ortam
    kokenler: list[Path] = []
    for degisken in _WINDOWS_SISTEM_DEGISKENLERI:                      # AYNEN araclar.py:120-124
        ham = (ortam.get(degisken) or "").strip()
        if ham:
            kokenler.append(Path(ham))
    return kokenler


def ornek_yol(*parcalar: str) -> str:
    """Kullanıcıya gösterilen örnek yol metni (Windows sürücü harfli, Mac /Users/...)."""
    if tur() == "mac":
        return "/".join(("/Users/kullanici",) + parcalar)
    return "\\".join(("C:",) + parcalar)        # "C:\Dava", "C:\Dava\klasör" — AYNEN araclar.py:154,160


def yerel_yol_istegi() -> str:
    """Yerel yol isteyen Türkçe uyarı metni."""
    return "Yerel bir yol verin" if tur() == "mac" else "Sürücü harfli yerel bir yol verin"


def libreoffice_adaylari() -> list[Path]:
    """LibreOffice ``soffice`` ikilisinin PATH dışında aranacağı yollar (K11 eski biçim dönüştürme)."""
    if tur() == "windows":
        adaylar: list[Path] = []
        for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            base = os.environ.get(env)
            if base:
                adaylar.append(Path(base) / "LibreOffice" / "program" / "soffice.exe")
        return adaylar
    if tur() == "mac":
        ic = Path("LibreOffice.app", "Contents", "MacOS", "soffice")
        return [Path("/Applications") / ic, _ev() / "Applications" / ic]     # yöneticisiz kurulum ev klasöründe
    return [Path("/usr/bin/soffice"), Path("/usr/local/bin/soffice"), Path("/opt/libreoffice/program/soffice")]
