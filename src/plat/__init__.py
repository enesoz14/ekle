"""Platform katmanı (Mac hazırlığı, SIRA5P). Platform farkları YALNIZ bu pakettedir; diğer modüller
os.name / sys.platform denetlemez. Windows'ta her değer bugünkü kodla birebir aynıdır."""
from __future__ import annotations

import sys
from typing import Optional

_ZORLA: Optional[str] = None          # yalnız testler: "windows" | "mac" | "linux"
TURLER = ("windows", "mac", "linux")


def tur() -> str:
    """Çalışılan platform: "windows" | "mac" | "linux" (testte `_ZORLA` geçerlidir)."""
    if _ZORLA is not None:
        if _ZORLA not in TURLER:
            raise ValueError(f"Bilinmeyen platform: {_ZORLA!r}")
        return _ZORLA
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "mac"
    return "linux"


def windows_mu() -> bool:
    return tur() == "windows"


def mac_mu() -> bool:
    return tur() == "mac"
