"""Onay kapısı (4.6): istemciye giden her müvekkil METNİ kullanıcı onayından geçer.

Kural özeti:
* Onay DAVA BAŞINA verilir. Dava kimliği dilekçe + müvekkil klasörü yollarından türetilen
  sabit bir özettir (``dava_kimligi``); yollar değişmedikçe kimlik değişmez.
* Onay YALNIZ kullanıcıdan gelir: masaüstü uygulaması ya da yerel yapılandırma. İki kaynak
  okunur: ``EKLE_MCP_ONAY`` ortam değişkeni (virgülle ayrılmış dava kimlikleri) ve
  kullanıcı profilindeki imzalı kayıt (LOCALAPPDATA altında EKLE/mcp_onay). MCP araçları ONAY
  VERMEZ; istemci kayıt yolunu bilmez ve araç çıktısında yol yer almaz.
* Onay yoksa araçlar yalnız üst bilgi döner (sayı, tür, sayfa aralığı) — METİN YOK.

Bu modül ağ kullanmaz; `src.ui` (PyQt6) içe aktarmaz.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from src import yasal_metinler
from src.plat import yollar
from src.session import CaseSession

log = logging.getLogger("ekle.mcp.onay")

#: Test/yönetici için onay klasörünü geçersiz kılan değişken (araç çıktısında yer almaz).
ONAY_KLASORU_DEGISKENI = "EKLE_MCP_ONAY_KLASORU"
#: Masaüstü uygulamasının/yapılandırmanın onay verebildiği ortam değişkeni.
ONAY_ORTAM_DEGISKENI = "EKLE_MCP_ONAY"
#: Çalışma klasörü adı (motorun `work_dir` kuralıyla aynı).
CALISMA_KLASORU = "_calisma"

#: Onaylı metin akışında sayfa başına gönderilecek en çok karakter (veri azaltma, 4.7).
SAYFA_KARAKTER_SINIRI = 2000


def _norm(yol: Path | str) -> str:
    """Yolu karşılaştırılabilir biçime getirir (mutlak, eğik çizgi, küçük harf)."""
    try:
        cozulmus = Path(yol).resolve()
    except OSError:              # erişilemeyen yol: ham metin karşılaştırılır
        cozulmus = Path(yol)
    return str(cozulmus).replace("\\", "/").lower()


def dava_kimligi(dilekce: Path | str, klasor: Path | str) -> str:
    """Dava kimliği: dilekçe + klasör yolundan üretilen sabit kısa özet (16 hane)."""
    ham = f"{_norm(dilekce)}|{_norm(klasor)}"
    return hashlib.sha1(ham.encode("utf-8")).hexdigest()[:16]


def metin_surumu(oturum: CaseSession) -> str:
    """Gönderilecek metnin sürüm özeti (dilekçe adı + her belgenin adı, sayfa sayısı ve ``sha256`` değeri).

    Onayla birlikte saklanır; belge eklenir, çıkarılır ya da içeriği değişirse onay düşer. Dilekçe bilerek yalnız
    adıyla girer: avukat onu yazarken sürekli değiştirir, her kayıtta yeniden onay istenmez.
    """
    motor = oturum.engine
    parcalar: list[str] = [motor.petition.name if motor.petition is not None else ""]
    for belge in motor.documents:
        ozet = f":{belge.sha256}" if belge.sha256 else ""     # okunamayan belgede özet yok
        parcalar.append(f"{belge.original_name}:{belge.page_count}{ozet}")
    return hashlib.sha1("|".join(parcalar).encode("utf-8")).hexdigest()[:12]


def _kok() -> Path:
    """Onay kayıtlarının kullanıcı profili altındaki klasörü (MCP istemcisi yolu BİLMEZ/SEÇEMEZ).

    ``EKLE_MCP_ONAY_KLASORU`` yalnız testler ve yönetici içindir; araç çıktılarında asla yer almaz.
    """
    ozel = (os.environ.get(ONAY_KLASORU_DEGISKENI) or "").strip()
    if ozel:
        return Path(ozel)
    return yollar.onay_dizini()


def dosya_yolu(cikti: Optional[Path | str] = None, kimlik: str = "") -> Path:
    """Dava onay kaydının yolu (kullanıcı profilinde). ``cikti`` geriye uyumluluk için, KULLANILMAZ."""
    return _kok() / f"{kimlik or 'dava'}.json"


def _sir() -> bytes:
    """Kurulum sırrı (HMAC anahtarı); yoksa üretilir. Kullanıcı profilinde, çıktı klasöründe DEĞİL."""
    yol = _kok() / "mcp_sir.bin"
    try:
        if yol.is_file():
            ham = yol.read_bytes()
            if len(ham) >= 32:
                return ham
        yol.parent.mkdir(parents=True, exist_ok=True)
        ham = secrets.token_bytes(32)
        yol.write_bytes(ham)
        return ham
    except OSError as hata:
        log.warning("Onay sırrı okunamadı/yazılamadı: %s", hata)
        return b""


def _imza(kimlik: str, surum: str, zaman: str, yasal: Optional[str] = None) -> str:
    """Kaydın HMAC imzası. ``yasal`` (sorumluluk METNİ sürümü) verilirse imzaya katılır; ``None`` = eski biçimli kayıt
    (alan yok; yalnız eski imzayı doğrulamak içindir, yeni kayıt HER ZAMAN yasal sürümle imzalanır)."""
    sir = _sir()
    if not sir:
        return ""
    ham = f"{kimlik}|{surum}|{zaman}" if yasal is None else f"{kimlik}|{surum}|{zaman}|{yasal}"
    return hmac.new(sir, ham.encode("utf-8"), hashlib.sha256).hexdigest()


def yasal_surum() -> str:
    """Güncel sorumluluk metninin sürümü (çağrı anında okunur; metin değişirse eski onaylar düşer)."""
    return str(yasal_metinler.SORUMLULUK_SURUMU)


def _ortam_kimlikleri() -> set[str]:
    """`EKLE_MCP_ONAY` değişkenindeki dava kimlikleri (virgül/noktalı virgülle ayrılabilir)."""
    ham = (os.environ.get(ONAY_ORTAM_DEGISKENI) or "").strip()
    if not ham:
        return set()
    return {parca.strip() for parca in ham.replace(";", ",").split(",") if parca.strip()}


def _kayit_oku(kimlik: str) -> Optional[dict]:
    """Dava onay kaydı; bozuk/eksik/imzasız dosya onay SAYILMAZ (``None``)."""
    yol = dosya_yolu(kimlik=kimlik)
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(veri, dict) or str(veri.get("dava_kimligi", "")) != kimlik:
        return None
    if veri.get("onayli") is not True:                    # yalnız gerçek boolean True (KUSUR-44)
        return None
    yasal = veri.get("yasal_metin_surumu")
    if yasal is not None and not isinstance(yasal, str):
        return None
    # Alan yoksa = eski biçimli kayıt: eski imza biçimiyle doğrulanır, `yasal_metin_surumu` None kalır (yeniden onay gerekir).
    beklenen = _imza(kimlik, str(veri.get("metin_surumu", "")), str(veri.get("zaman", "")), yasal)
    if not beklenen or not hmac.compare_digest(beklenen, str(veri.get("imza", ""))):
        log.warning("Onay kaydı imzası geçersiz: dava=%s", kimlik)
        return None
    return veri


def durum(kimlik: str, metin_surumu_ozeti: str,
          cikti: Optional[Path | str] = None) -> dict:
    """Onay durumunu JSON dostu sözlük olarak döner (onay VERMEZ, yalnız okur).

    Kayıttaki metin sürümü güncel sürümle uyuşmuyorsa (belge eklendi/çıkarıldı/değişti) onay düşer.
    Kayıttaki YASAL metin sürümü (sorumluluk reddi metninin özeti) güncelden farklıysa ya da kayıtta yoksa (eski onay)
    onay yine düşer: ``onay_kaynagi == "yasal_metin_degisti"``. Ortam değişkeniyle verilen onay bundan etkilenmez.
    """
    sonuc: dict = {
        "dava_kimligi": kimlik,
        "metin_surumu": metin_surumu_ozeti,
        "onayli": False,
        "onay_kaynagi": "yok",
        "onay_zamani": None,
        "onaylanan_metin_surumu": None,
        "yasal_metin_surumu": yasal_surum(),
    }
    if kimlik in _ortam_kimlikleri():
        sonuc.update(onayli=True, onay_kaynagi="ortam",
                     onaylanan_metin_surumu=metin_surumu_ozeti)
        return sonuc
    kayit = _kayit_oku(kimlik)
    if kayit is None:
        return sonuc
    if kayit.get("yasal_metin_surumu") != yasal_surum():
        # sorumluluk METNİ değişti (ya da kayıt eski biçimli = yasal sürüm yok): kullanıcı yeni metni okuyup yeniden onaylamalı
        sonuc["onay_kaynagi"] = "yasal_metin_degisti"
        sonuc["onaylanan_metin_surumu"] = kayit.get("metin_surumu")
        return sonuc
    if str(kayit.get("metin_surumu", "")) != metin_surumu_ozeti:
        sonuc["onay_kaynagi"] = "surum_degisti"          # eski onay, belge kümesi değişti
        sonuc["onaylanan_metin_surumu"] = kayit.get("metin_surumu")
        return sonuc
    sonuc.update(onayli=True, onay_kaynagi="dosya", onay_zamani=kayit.get("zaman"),
                 onaylanan_metin_surumu=kayit.get("metin_surumu"))
    return sonuc


#: KUSUR-68b: Windows'ta dosya kısa süre kilitli kalabilir — yeniden deneme sayısı ve aralığı (sn).
YENIDEN_DENEME = 3
YENIDEN_DENEME_ARALIK = 0.05


def _yeniden_dene(islev, aciklama: str) -> bool:
    """`islev`i `PermissionError`/`OSError` durumunda 3 kez 50 ms arayla dener.

    Başarılıysa ``True``; denemeler tükenirse (ya da dosya yoksa) çökme yerine ``False``.
    """
    for deneme in range(1, YENIDEN_DENEME + 1):
        try:
            islev()
            return True
        except FileNotFoundError:
            return False
        except OSError as hata:                 # PermissionError bunun alt sınıfı (Windows kilidi)
            if deneme >= YENIDEN_DENEME:
                log.warning("%s: %s (deneme %d/%d)", aciklama, hata, deneme, YENIDEN_DENEME)
                return False
            log.debug("%s: %s — yeniden denenecek (%d/%d)", aciklama, hata, deneme, YENIDEN_DENEME)
            time.sleep(YENIDEN_DENEME_ARALIK)
    return False


def onay_ver(kimlik: str, metin_surumu_ozeti: str, cikti: Optional[Path | str] = None,
             zaman: Optional[str] = None, yasal_metin_surumu: Optional[str] = None) -> Path:
    """Yerel onay kaydını İMZALI olarak YAZAR (``cikti`` geriye uyumluluk için, kullanılmaz).

    Bu işlevi MCP araçları ÇAĞIRMAZ: onayı kullanıcı (masaüstü uygulaması ya da yerel
    yapılandırma) verir. Testler ve masaüstü arayüzü bu yardımcıyı kullanır.
    """
    yol = dosya_yolu(kimlik=kimlik)
    zaman = zaman or datetime.now().isoformat(timespec="seconds")
    yasal = yasal_metin_surumu if yasal_metin_surumu is not None else yasal_surum()
    imza = _imza(kimlik, metin_surumu_ozeti, zaman, yasal)
    if not imza:
        raise ValueError("Onay sırrı oluşturulamadı; onay kaydedilemedi.")
    yol.parent.mkdir(parents=True, exist_ok=True)
    gecici = yol.with_suffix(".tmp")

    def yaz() -> None:
        gecici.write_text(json.dumps({"dava_kimligi": kimlik, "metin_surumu": metin_surumu_ozeti,
                                      "yasal_metin_surumu": yasal, "onayli": True, "zaman": zaman,
                                      "imza": imza},
                                     ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(gecici, yol)

    if not _yeniden_dene(yaz, "Onay kaydı yazılamadı"):        # KUSUR-68b: kilitliyse yeniden dene
        try:
            gecici.unlink()
        except OSError:
            pass
        raise PermissionError("Onay kaydı yazılamadı: dosya kilitli. Birkaç saniye sonra "
                              "yeniden deneyin.")
    log.info("MCP veri gönderme onayı yazıldı: dava=%s", kimlik)
    return yol


def onay_kaldir(cikti: Optional[Path | str] = None, kimlik: Optional[str] = None) -> bool:
    """Onayı geri alır (kimlik verilirse yalnız o davayı; verilmezse tüm kayıtları). Silindiyse ``True``."""
    if kimlik is not None:
        yol = dosya_yolu(kimlik=kimlik)
        if yol.is_file():
            return _yeniden_dene(yol.unlink, "Onay kaydı silinemedi")   # KUSUR-68b
        return False
    silindi = False
    kok = _kok()
    if kok.is_dir():
        for yol in kok.glob("*.json"):
            silindi = _yeniden_dene(yol.unlink, "Onay kaydı silinemedi") or silindi
    return silindi
