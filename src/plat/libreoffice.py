"""LibreOffice'in ihtiyaç anında kurulması (Windows: winget).

Word (.docx/.doc/.rtf/.odt) dilekçeyi PDF'e çevirmek için bilgisayarda Microsoft Word ya da LibreOffice gerekir.
İkisi de yoksa uygulama, kullanıcı onaylarsa LibreOffice'i ``winget`` ile kurmayı önerir. Kurulum belge verisi
göndermez; yalnız resmi paket indirilir ve kullanıcının onayıyla çalışır.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

from src.plat import sistem

log = logging.getLogger("ekle")

INDIRME_ADRESI = "https://www.libreoffice.org/download"
WINGET_PAKET_KIMLIGI = "TheDocumentFoundation.LibreOffice"
#: Dilekçe PDF'e dönüştürülürken Word/LibreOffice isteyen uzantılar (PDF ve UDF buna gerek duymaz).
DONUSUM_UZANTILARI = (".docx", ".doc", ".rtf", ".odt")


def _legacy():
    """``legacy_petition`` geç içe aktarılır (platform katmanı ayrıştırıcıya yüklenme anında bağımlı olmasın)."""
    from src.parsers import legacy_petition

    return legacy_petition


def soffice_var() -> bool:
    """Bu bilgisayarda LibreOffice (``soffice``) bulunuyor mu?"""
    try:
        return _legacy().find_soffice() is not None
    except Exception:  # noqa: BLE001
        return False


def gerekli_mi(dilekce_yolu) -> bool:
    """Dilekçe PDF'e Word/LibreOffice ile çevrilecek bir biçimde (.docx/.doc/.rtf/.odt) ve bilgisayarda ikisi de yok mu?"""
    if not dilekce_yolu:
        return False
    if Path(str(dilekce_yolu)).suffix.lower() not in DONUSUM_UZANTILARI:
        return False
    try:
        if sistem.word_com_kayitli():
            return False
    except Exception:  # noqa: BLE001
        return False
    return not soffice_var()


def winget_var() -> bool:
    """``winget`` komutu bulunuyor mu?"""
    return shutil.which("winget") is not None


def winget_komutu() -> list[str]:
    return ["winget", "install", "--id", WINGET_PAKET_KIMLIGI, "-e", "--silent",
            "--accept-package-agreements", "--accept-source-agreements"]


def kur(zaman_asimi: float = 1800) -> bool:
    """LibreOffice'i ``winget`` ile sessiz kurar (konsol penceresi açılmaz; Windows yönetici izni isteyebilir).
    Dönüş: kurulum bitince ``soffice`` bulunuyor mu. Zaman aşımında da son durum denetlenir."""
    try:
        kod = sistem.sessiz_calistir(winget_komutu(), zaman_asimi)
    except (OSError, ValueError) as hata:
        log.warning("LibreOffice kurulumu başlatılamadı: %s", hata)
        return False
    if kod is None:
        log.warning("LibreOffice kurulumu %s sn içinde bitmedi", zaman_asimi)
    else:
        log.info("LibreOffice winget kurulumu bitti (çıkış kodu %s)", kod)
    return soffice_var()
