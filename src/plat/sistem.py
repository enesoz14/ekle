"""Sistem entegrasyonu (SIRA5P): alt süreç bayrakları, klasör açma, uygulama kimliği,
başlık çubuğu renkleri, kısayol metinleri ve güncelleme desteği."""
from __future__ import annotations

import os
import platform
import re
import subprocess

from src.plat import tur


def gizli_surec_bayraklari() -> int:
    """Alt süreç penceresiz açılsın (Windows); diğerlerinde 0."""
    if tur() == "windows":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)                # AYNEN sysinfo.py:90
    return 0


def sessiz_calistir(komut: list[str], zaman_asimi: float) -> "int | None":
    """Komutu pencere/konsol açmadan, çıktısız çalıştırır ve bitmesini bekler: çıkış kodu. Zaman aşımında None
    (süreç öldürülür). Başlatılamazsa ``OSError``/``ValueError`` dışarı çıkar."""
    try:
        return subprocess.run(komut, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=zaman_asimi,
                              creationflags=gizli_surec_bayraklari()).returncode
    except subprocess.TimeoutExpired:
        return None


def klasoru_ac(yol) -> bool:
    """Klasörü dosya yöneticisinde açar; başarısızsa False (istisna dışarı çıkmaz)."""
    try:
        if tur() == "windows":
            os.startfile(str(yol))  # type: ignore[attr-defined]       # AYNEN dialogs.py:277
            return True
        if tur() == "mac":
            subprocess.Popen(["open", str(yol)], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    except Exception:  # noqa: BLE001
        return False
    return False


def uygulama_kimligi_ayarla(kimlik: str) -> None:
    """Windows görev çubuğu kimliği (main.py:62-69 AYNEN); diğerlerinde hiçbir şey yapmaz."""
    if tur() != "windows":
        return
    import ctypes
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(kimlik)
    except Exception:  # noqa: BLE001
        pass


def one_getirme_izni_ver() -> None:
    """Windows: çalışan EKLE penceresinin ön plana gelmesine izin verir (ikinci başlatan süreç çağırır;
    aksi halde Windows yalnız görev çubuğunu yanıp söndürür). Diğerlerinde hiçbir şey yapmaz."""
    if tur() != "windows":
        return
    import ctypes
    try:
        ctypes.windll.user32.AllowSetForegroundWindow(-1)   # ASFW_ANY
    except Exception:  # noqa: BLE001
        pass


def windows_baslik_cubugu_boya(hwnd: int, ozellikler) -> None:
    """Windows 11 başlık çubuğu renkleri (main_window.py:_blend_title_bar AYNEN); diğerlerinde yok."""
    if tur() != "windows":
        return
    import ctypes
    from ctypes import wintypes
    h = wintypes.HWND(hwnd)
    set_attr = ctypes.windll.dwmapi.DwmSetWindowAttribute
    for attr, value in ozellikler:
        v = ctypes.c_int(value)
        try:
            set_attr(h, ctypes.c_uint(attr), ctypes.byref(v), ctypes.sizeof(v))
        except Exception:  # noqa: BLE001 — eski Windows sürümlerinde sessizce geç
            pass


def kisayol(metin: str) -> str:
    """Kullanıcıya gösterilen kısayol metni: Windows'ta AYNEN; Mac'te Ctrl+Z → ⌘Z, Ctrl+ → ⌘+, Ctrl/ → ⌘/."""
    if tur() != "mac":
        return metin
    metin = re.sub(r"Ctrl\+([A-Z])\b", "⌘\\1", metin)
    return metin.replace("Ctrl+", "⌘+").replace("Ctrl/", "⌘/")


OLLAMA_EN_DUSUK_MACOS = 14


def ollama_destekleniyor() -> bool:
    """Ollama'nın Mac uygulaması macOS 14 ve üstünü ister. Diğer platformlarda ve sürüm okunamazsa True."""
    if tur() != "mac":
        return True
    surum = platform.mac_ver()[0]
    if not surum or surum == "10.16":            # 10.16: eski SDK uyumluluk yanıtı, gerçek sürüm bilinmiyor
        return True
    try:
        return int(surum.split(".")[0]) >= OLLAMA_EN_DUSUK_MACOS
    except ValueError:
        return True


def guncelleme_destekleniyor() -> bool:
    """Kendini güncelleme (Inno Setup) yalnız Windows'ta; Mac akışı Aşama 6'da."""
    return tur() != "mac"


def word_com_kayitli() -> bool:
    """Windows'ta Microsoft Word COM sınıfı kayıtlı mı (HKCR\\Word.Application). Diğer platformlarda False."""
    if tur() != "windows":
        return False
    try:
        import winreg

        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "Word.Application"))
    except Exception:  # noqa: BLE001
        return False
    return True
