"""Dosya yolu adları (SIRA5P): yol eşitliği anahtarı, görünen ad metni ve Windows'un uzun yol sınırı.

Uzun yol (yalnız Windows, LongPathsEnabled=0): tam yolu 260 karakter ve üstü olan dosya önekisiz açılamaz.
Böyle bir dosya ``work_dir/uzun/<özet>/<kısa ad>`` altına kopyalanır ve oradan işlenir; kaynağa dokunulmaz.
Kopyanın yanındaki ``_kaynak.txt`` özgün yolu tutar (``asil_yol``)."""
from __future__ import annotations

import hashlib
import os
import shutil
import unicodedata
from pathlib import Path

from src.plat import tur


def yol_anahtari(yol_metni: str) -> str:
    """Yol eşitliği anahtarı: Windows'ta os.path.normcase (AYNEN controller.py:54); Mac'te NFC + casefold (APFS harf duyarsız)."""
    if tur() == "mac":
        return unicodedata.normalize("NFC", yol_metni).casefold()
    return os.path.normcase(yol_metni)


def ad_metni(ad: str) -> str:
    """Dosya adından türetilen metin: Mac'te NFC (Finder/ZIP adları NFD gelir); Windows'ta AYNEN."""
    if tur() == "mac":
        return unicodedata.normalize("NFC", ad)
    return ad


UZUN_YOL_SINIRI = 260        # MAX_PATH: bu uzunluk ve üstü önekisiz açılamaz
EN_UZUN_YOL = UZUN_YOL_SINIRI - 1
# Çıktı klasörünün altında HER davada gereken en uzun alt yol: "\\_calisma\\pdf\\<32 hane>.pdf" (50 karakter).
# Ek/dilekçe adına bağlı daha uzun adlar çıktı alınırken ayrıca hesaplanır (controller._cikti_denetle).
EN_KISA_ALT_YOL = len("/_calisma/pdf/") + 32 + len(".pdf")
_KOPYA_KLASORU = "uzun"
_KAYNAK_DOSYASI = "_kaynak.txt"


def uzun_mu(yol) -> bool:
    """Windows'ta yol, önekisiz açılamayacak kadar uzun mu? Diğer platformlarda hep False."""
    return tur() == "windows" and len(os.path.abspath(yol)) >= UZUN_YOL_SINIRI


def onekli(yol) -> str:
    r"""Windows'ta ``\\?\`` (UNC için ``\\?\UNC\``) önekli mutlak yol; diğer platformlarda aynen."""
    if tur() != "windows" or str(yol).startswith("\\\\?\\"):
        return str(yol)
    tam = os.path.abspath(yol)
    if tam.startswith("\\\\"):
        return "\\\\?\\UNC\\" + tam[2:]
    return "\\\\?\\" + tam


def erisim_yolu(yol) -> str:
    """Dosya işlemlerinde kullanılacak yol: yalnız uzunsa önekli, kısaysa AYNEN."""
    return onekli(yol) if uzun_mu(yol) else str(yol)


def cikti_klasoru_uzun_mu(yol, alt_yol: int = EN_KISA_ALT_YOL) -> bool:
    """``alt_yol`` karakterlik (baştaki ayraç dahil) çıktı dosyası bu klasöre sığmıyor mu? (yalnız Windows)"""
    return tur() == "windows" and len(os.path.abspath(yol)) + alt_yol > EN_UZUN_YOL


def yedek_cikti_klasoru(dilekce_klasoru) -> Path:
    """Dilekçe klasörü çok uzunken varsayılan çıktı yeri: ``Belgeler/EKLE_Cikti/dava_<özet>``."""
    return Path.home() / "Documents" / "EKLE_Cikti" / f"dava_{_ozet(dilekce_klasoru)[:8]}"


def _ozet(yol) -> str:
    return hashlib.sha1(yol_anahtari(os.path.abspath(yol)).encode("utf-8", "surrogatepass")).hexdigest()


def kisa_kopya(yol, work_dir, en_uzun_ad: int = 80) -> Path:
    """Uzun yoldaki dosyayı work_dir altına kısa adla kopyalar (güncelse yeniden kopyalamaz) ve kopyayı döndürür.

    Hata durumunda ``OSError`` yükselir (work_dir'in kendisi çok uzunsa da)."""
    yol = Path(yol)
    klasor = Path(work_dir) / _KOPYA_KLASORU / _ozet(yol)[:12]
    bos = UZUN_YOL_SINIRI - 1 - len(os.path.abspath(klasor)) - 1
    sinir = min(en_uzun_ad, bos)
    ek = yol.suffix
    if sinir < len(ek) + 4:
        raise OSError("çalışma klasörünün yolu çok uzun")
    ad = yol.name if len(yol.name) <= sinir else yol.stem[:sinir - len(ek)].rstrip(" .") + ek
    if ad == _KAYNAK_DOSYASI:
        ad = "_" + ad
    hedef = klasor / ad
    os.makedirs(klasor, exist_ok=True)
    kaynak = onekli(yol)
    bilgi = os.stat(kaynak)
    try:
        eski = os.stat(hedef)
        guncel = eski.st_size == bilgi.st_size and abs(eski.st_mtime - bilgi.st_mtime) < 2
    except OSError:
        guncel = False
    if not guncel:
        gecici = klasor / "_kopya.tmp"
        shutil.copyfile(kaynak, gecici)          # salt okunur özniteliği taşınmasın
        os.utime(gecici, (bilgi.st_atime, bilgi.st_mtime))
        os.replace(gecici, hedef)
    (klasor / _KAYNAK_DOSYASI).write_text(os.path.abspath(yol), encoding="utf-8", errors="surrogatepass")
    return hedef


def asil_yol(yol) -> Path:
    """``kisa_kopya`` ile üretilmiş kopyanın özgün yolu; kopya değilse ``yol`` aynen."""
    yol = Path(yol)
    if yol.parent.parent.name != _KOPYA_KLASORU:
        return yol
    try:
        asil = Path((yol.parent / _KAYNAK_DOSYASI).read_text(encoding="utf-8", errors="surrogatepass"))
    except OSError:
        return yol
    return asil if yol.parent.name == _ozet(asil)[:12] else yol

