"""“Geri Bildirim Gönder” e-postasının adresi, konusu, gövdesi ve ``mailto:`` bağlantısı (11.11.2026).

Bu modül HİÇBİR ağ isteği atmaz ve hiçbir şey göndermez: yalnız kullanıcının kendi e-posta programında
ya da tarayıcısında (Gmail / Outlook.com “yeni ileti” sayfası) açılacak taslağın bağlantısını kurar;
iletiyi kullanıcı kendisi gönderir. Gövdeye yalnız sürüm / işletim sistemi / yapay zekâ durumu / ekran bilgisi
eklenir; dilekçe, müvekkil, dosya adı veya klasör yolu gibi DAVA VERİSİ ASLA eklenmez.
"""

from __future__ import annotations

import platform
from typing import Optional
from urllib.parse import quote

from src import plat
from src.version import APP_VERSION

GERI_BILDIRIM_ADRESI = "enes.ozhan@outlook.com"
KONU = "EKLE - Geri Bildirim"
GELISTIREN = "Av. Enes Özhan"

BILGI_BASLIGI = "— Otomatik eklenen bilgiler (lütfen silmeyin) —"
GIZLILIK_NOTU = "Not: Lütfen müvekkil bilgisi veya dava belgesi eklemeyin."

#: Sol paneldeki yapay zekâ durum anahtarları (``src.ui.workers.OLLAMA_*``) → kullanıcıya okunur metin.
AI_DURUM_METNI = {
    "ok": "hazır",
    "partial": "kısmen hazır",
    "down": "kapalı (Ollama'ya ulaşılamıyor)",
    None: "denetleniyor",
}


def isletim_sistemi() -> str:
    """Okunur işletim sistemi adı: ``Windows 11 Pro (10.0.26300)``, ``macOS 14.5 (arm64)`` gibi."""
    try:
        if plat.windows_mu():
            surum, yapi, *_ = platform.win32_ver()
            parcalar = yapi.split(".")
            # Windows 11, çekirdek sürümünü "10" bildirir; 22000 ve üstü yapı numarası Windows 11'dir.
            ana = "11" if len(parcalar) >= 3 and parcalar[2].isdigit() and int(parcalar[2]) >= 22000 else surum
            baski = ""
            try:
                baski = platform.win32_edition() or ""
            except Exception:  # noqa: BLE001
                pass
            baski_adi = {"Professional": "Pro", "Core": "Home", "Enterprise": "Enterprise",
                         "Education": "Education"}.get(baski, baski)
            ad = f"Windows {ana}" + (f" {baski_adi}" if baski_adi else "")
            return f"{ad} ({yapi})" if yapi else ad
        if plat.mac_mu():
            surum = platform.mac_ver()[0]
            return f"macOS {surum} ({platform.machine()})".strip()
        return platform.platform()
    except Exception:  # noqa: BLE001 - bilgi toplanamazsa taslak yine açılabilmeli
        return platform.system() or "bilinmiyor"


def aktif_model_adlari() -> str:
    """Bu çalıştırmada seçili yerel modeller (``qwen2.5:7b`` vb.); belirlenemezse boş metin."""
    try:
        from src.ai_local.ollama_client import aktif_model_secimi

        secim = aktif_model_secimi()
        adlar = []
        for ad in (secim.hakem, secim.ceviri):
            if ad and ad not in adlar:
                adlar.append(ad)
        return ", ".join(adlar)
    except Exception:  # noqa: BLE001
        return ""


def sistem_bilgileri(ai_durumu: Optional[str] = None, ai_acik: bool = True, modeller: str = "",
                     ekran: str = "", isletim: Optional[str] = None) -> list[str]:
    """Gövdeye eklenecek bilgi satırları (dava verisi içermez)."""
    ai = AI_DURUM_METNI.get(ai_durumu, AI_DURUM_METNI[None])
    satir_ai = f"Yapay zekâ: {'Açık' if ai_acik else 'Kapalı'} · {ai}"
    if modeller:
        satir_ai += f" · {modeller}"
    satirlar = [
        f"EKLE sürümü: {APP_VERSION}",
        f"İşletim sistemi: {isletim if isletim is not None else isletim_sistemi()}",
        satir_ai,
    ]
    if ekran:
        satirlar.append(f"Ekran: {ekran}")
    return satirlar


def govde(bilgiler: list[str]) -> str:
    """Taslağın gövdesi: kullanıcıya yazma alanı, sonra otomatik bilgiler ve gizlilik notu."""
    return "\r\n".join(["Mesajınızı buraya yazın:", "", "", "", BILGI_BASLIGI, *bilgiler, "", GIZLILIK_NOTU])


def mailto_url(govde_metni: str, adres: str = GERI_BILDIRIM_ADRESI, konu: str = KONU) -> str:
    """RFC 6068 ``mailto:`` bağlantısı; boşluk ``%20``, satır sonu ``%0D%0A`` (``+`` KULLANILMAZ)."""
    return f"mailto:{adres}?subject={quote(konu, safe='')}&body={quote(govde_metni, safe='')}"


def gmail_url(govde_metni: str, adres: str = GERI_BILDIRIM_ADRESI, konu: str = KONU) -> str:
    """Gmail'in web “yeni ileti” sayfası, alıcı/konu/gövde dolu (varsayılan e-posta programı gerekmez)."""
    return ("https://mail.google.com/mail/?view=cm&fs=1"
            f"&to={quote(adres, safe='@')}&su={quote(konu, safe='')}&body={quote(govde_metni, safe='')}")


def outlook_url(govde_metni: str, adres: str = GERI_BILDIRIM_ADRESI, konu: str = KONU) -> str:
    """Outlook.com'un web “yeni ileti” sayfası, alıcı/konu/gövde dolu."""
    return ("https://outlook.live.com/mail/0/deeplink/compose"
            f"?to={quote(adres, safe='@')}&subject={quote(konu, safe='')}&body={quote(govde_metni, safe='')}")


def kopyalanacak_metin(govde_metni: str, adres: str = GERI_BILDIRIM_ADRESI, konu: str = KONU) -> str:
    """E-posta programı açılamazsa panoya kopyalanan metin (adres + konu + gövde)."""
    return f"Kime: {adres}\r\nKonu: {konu}\r\n\r\n{govde_metni}"
