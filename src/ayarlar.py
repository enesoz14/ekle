"""Kalıcı kullanıcı ayarları (SIRA5A A1).

MCP süreci de okuyacağı için Qt'ye bağlı QSettings yerine sade JSON kullanılır.
Klasör kuralı `src/plat/yollar.py` içindedir; bu dosya platform bilmez.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from src.plat import yollar

log = logging.getLogger(__name__)

AYAR_KLASORU_DEGISKENI = "EKLE_AYAR_KLASORU"
# rehber_*: ilk açılış rehberi (src/ui/widgets/rehber.py) — bitti mi, kaldığı adım, bölüm ("" = A: dosyalar + analiz;
#   "b" = A tamamlandı, sonuç ekranı bölümü ilk analizden sonra gösterilecek).
# dilekce_yz_*: dilekçe ek tespitinde yerel yapay zekâ sınıflayıcı (Y1-Y3):
#   dilekce_yz_modu  "A" yalnız kural (sınıflayıcı çağrılmaz; varsayılan) · "B" yapay zekâ önerir, avukat onaylar ·
#                    "C" güven eşiğini aşanlar onaysız uygulanır (numara düzeltmesi HİÇ otomatik değil).
#                    Varsayılan 12.11.2026'da B'den A'ya çevrildi: 7b sınıflayıcının isabeti %53 çıktı, ön-işaretler
#                    avukatı yanıltmasın. Ayar dosyasında açıkça "B"/"C" yazanlar etkilenmez. B'ye dönüş kararı
#                    Y1b (istem iyileştirme) + Y5 (A/B/C ölçümü) sonrasında verilecek.
#   dilekce_yz_esik  C modunda otomatik karar için en düşük güven (0-100)
#   dilekce_yz_model sınıflayıcı modeli ("" = src/ai_local/atif_siniflayici.VARSAYILAN_MODEL)
# yz_*: yapay zekâ bileşenlerinin (Ollama modelleri) ilk açılışta indirilmesi (kurulum sihirbazı yalnız Ollama'yı kurar):
#   yz_buyuk_model        kullanıcı kurulumda güçlü modeli (qwen2.5:14b) seçti mi; sihirbaz
#                         `EKLE.exe --yz-model-tercihi buyuk|kucuk` ile yazar. True ise 14B de indirilir.
#   yz_indirme_onaylandi  kullanıcı indirmeyi onayladı mı (boyutu yazan karşılama balonunu geçti ya da "İndir" dedi);
#                         True ise sonraki açılışlarda eksik modellerin indirmesi kendiliğinden sürer.
# son_klasor: dosya/klasör seçme pencerelerinde en son kullanılan klasör ("" = henüz yok; Belgeler'den başlanır).
# guncelleme_denetimi: açılışta yeni sürüm bakılsın mı ("EKLE Hakkında" penceresindeki onay kutusu).
VARSAYILANLAR: dict = {"mcp_http_etkin": False, "rehber_bitti": False, "rehber_adim": 0, "rehber_bolum": "",
                       "dilekce_yz_modu": "A", "dilekce_yz_esik": 90, "dilekce_yz_model": "",
                       "yz_buyuk_model": False, "yz_indirme_onaylandi": False,
                       "son_klasor": "", "guncelleme_denetimi": True}
DILEKCE_YZ_MODLARI = ("A", "B", "C")


def ayar_dosyasi() -> Path:
    """Ayar dosyasının yolu: değişken doluysa orada, değilse kullanıcı ayar klasöründe."""
    kok = os.environ.get(AYAR_KLASORU_DEGISKENI) or ""
    if kok:
        return Path(kok) / "ayarlar.json"
    return yollar.ayar_dizini() / "ayarlar.json"


def _dosyadaki() -> dict:
    """Yalnız dosyada yazılı değerler (varsayılanlar eklenmez); okunamazsa boş sözlük."""
    yol = ayar_dosyasi()
    try:
        ham = json.loads(yol.read_text(encoding="utf-8"))
    except FileNotFoundError:
        ham = None
    except (OSError, ValueError) as hata:                     # bozuk JSON / okunamayan dosya
        log.warning("Ayar dosyası okunamadı (%s): %s", yol, hata)
        ham = None
    if isinstance(ham, dict):
        return ham
    if ham is not None:
        log.warning("Ayar dosyasının üst düzeyi sözlük değil: %s", yol)
    return {}


def oku() -> dict:
    """Varsayılanların kopyası ile dosyadaki değerleri birleştirir; hata durumunda varsayılanlar."""
    sonuc = dict(VARSAYILANLAR)
    sonuc.update(_dosyadaki())
    return sonuc


def yaz(anahtar: str, deger) -> None:
    """Tek anahtarı yazar; dosyadaki diğer anahtarlar korunur (atomik yazma)."""
    if anahtar not in VARSAYILANLAR:
        raise ValueError(f"Bilinmeyen ayar anahtarı: {anahtar!r}")
    yol = ayar_dosyasi()
    veri = _dosyadaki()          # varsayılanlar dosyaya yazılmaz; yalnız değiştirilen anahtar eklenir
    veri[anahtar] = deger
    yol.parent.mkdir(parents=True, exist_ok=True)
    gecici = yol.with_name(yol.name + ".tmp")
    try:
        gecici.write_text(json.dumps(veri, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(gecici, yol)
    except OSError:
        try:
            gecici.unlink()
        except OSError:
            pass
        raise


def mcp_http_etkin() -> bool:
    """MCP HTTP taşıması açık mı? Yalnız gerçek boolean True açık sayılır."""
    return oku().get("mcp_http_etkin") is True


def son_klasor() -> str:
    """Seçme pencerelerinde en son kullanılan klasör; kayıt yoksa ya da geçersizse ""."""
    ham = oku().get("son_klasor")
    return ham if isinstance(ham, str) else ""


def guncelleme_denetimi_acik() -> bool:
    """Açılışta güncelleme denetimi yapılsın mı? Yalnız gerçek boolean False kapalı sayılır."""
    return oku().get("guncelleme_denetimi") is not False


def dilekce_yz_modu() -> str:
    """Dilekçe yapay zekâ modu: "A" | "B" | "C". Geçersiz/okunamayan değer varsayılana ("A") düşer."""
    ham = oku().get("dilekce_yz_modu")
    ham = ham.strip().upper() if isinstance(ham, str) else ""
    return ham if ham in DILEKCE_YZ_MODLARI else VARSAYILANLAR["dilekce_yz_modu"]


def dilekce_yz_esik() -> float:
    """C modu güven eşiği (0-100); geçersiz değer varsayılana (90) düşer."""
    ham = oku().get("dilekce_yz_esik")
    if isinstance(ham, bool) or not isinstance(ham, (int, float)) or not 0 <= ham <= 100:
        return float(VARSAYILANLAR["dilekce_yz_esik"])
    return float(ham)


def dilekce_yz_model() -> str:
    """Kullanıcının seçtiği sınıflayıcı modeli; boşsa "" (varsayılan model kullanılır)."""
    ham = oku().get("dilekce_yz_model")
    return ham.strip() if isinstance(ham, str) else ""
