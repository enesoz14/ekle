"""Donanıma göre çeviri/analiz modeli seçimi.

Bu modül SAF bir fonksiyon sunar: donanım bilgisi, boş bellek, kullanıcı tercihi ve kurulu model listesi
DIŞARIDAN verilir; modül Ollama'ya, işletim sistemine ya da diske kendiliğinden sorgu YAPMAZ.

ÇEVİRİ MODELİ (KARAR 1 — D10 ölçümü sonrası):
``otomatik`` ve ``hizli`` tercihlerinde çeviri modeli HER MAKİNEDE küçük (7B); büyük model yalnız kullanıcı
"Yüksek kalite" seçerse ve donanım izin veriyorsa kullanılır (iki modelin karşılaştırmasında 14B anlamlı
daha iyi çıkmadı, ~2 kat yavaştı).

HAKEM MODELİ (KARAR 2: "hakem: tabloya göre"), ``tercih="otomatik"``:

    | Donanım                                | Hakem modeli   |
    |----------------------------------------|----------------|
    | NVIDIA ekran kartı >= 10 GB            | büyük (14B)    |
    | NVIDIA 6-10 GB ve RAM >= 24 GB         | büyük (14B)    |
    | NVIDIA 6-10 GB ve RAM < 24 GB          | küçük (7B)     |
    | Ekran kartı yok / < 6 GB (işlemcide)   | küçük (7B)     |

Ek kurallar:
  * ``hizli`` tercihinde iki model de küçük; "yüksek kalite"de (donanım izin veriyorsa) ikisi de büyük.
  * Çalışma anı bellek koruması: büyük model seçilmişken boş fiziksel bellek ``9,9 + 2 = 11,9 GB`` altındaysa
    o model bu çalıştırmada küçüğe düşürülür (``hizli_mod=True``) ve ``neden`` metni kullanıcıya bunu söyler.
  * "Yüksek kalite" (``tercih="yuksek"``) işlemcide yalnız RAM >= 20 GB ise izinlidir; değilse otomatik/hızlı
    davranış uygulanır ve gerekçe yazılır. Ekran kartı sınıfında (>= 6 GB kart) ek RAM koşulu aranmaz.
  * Seçilen model kurulu değilse diğerine düşülür — çeviri ve hakem AYRI AYRI; ikisi de kurulu değilse seçim
    korunur ve ``neden`` "yerel yapay zekâ olmadan devam edilecek" der (yedek yol çağıran tarafta).
  * Çeviri ya da hakem büyük modelken ölçülen hız ``4 token/sn`` altındaysa ``neden`` içine "hızlı mod
    önerilir" notu eklenir (davranış değişmez; bildirim çağıran tarafta bir kez gösterilir).
  * ``hizli_mod`` yalnız İKİ model de küçükken ``True`` (arayüzdeki "hızlı modda çalışılıyor" notu buna bakar).

Arayüzde model adı GÖSTERİLMEZ; kullanıcıya yalnız ``neden`` metni gösterilir (Türkçe, model adı içermez).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterable, Optional

if TYPE_CHECKING:  # pragma: no cover - yalnız tip denetimi için (döngüsel içe aktarma olmasın)
    from src.sysinfo import HardwareInfo

log = logging.getLogger("ekle.model_secimi")

# --------------------------------------------------------------------------- sabitler
MODEL_BUYUK = "qwen2.5:14b"
MODEL_KUCUK = "qwen2.5:7b"
MODEL_GB_BUYUK = 9.9      # büyük modelin bellekte kapladığı yaklaşık alan (4 bit)
MODEL_GB_KUCUK = 5.5      # küçük modelin bellekte kapladığı yaklaşık alan (4 bit)
MODEL_RAM_PAYI_GB = 2.0   # modelle birlikte çalışmak için gereken boş pay
GPU_TAM_VRAM_GB = 10.0    # bu kartın üstünde büyük model rahat sığar
GPU_ESIK_VRAM_GB = 6.0    # bu kartın altı işlemci gibi sayılır (sysinfo.GPU_PARTIAL_VRAM_GB ile aynı)
TAM_RAM_GB = 24.0         # kısmi kart + bu kadar RAM -> büyük model
YUKSEK_KALITE_MIN_RAM_GB = 20.0   # işlemcide "yüksek kalite" için gereken en az RAM
DUSUK_HIZ_TPS = 4.0       # büyük modelde bu hızın altı "hızlı mod önerilir" bildirimi

TERCIH_OTOMATIK = "otomatik"
TERCIH_HIZLI = "hizli"
TERCIH_YUKSEK = "yuksek"
TERCIHLER = (TERCIH_OTOMATIK, TERCIH_HIZLI, TERCIH_YUKSEK)

# Kullanıcıya gösterilen gerekçeler: Türkçe, teknik terim ve model adı YOK.
_NEDEN_HIZLI = "Hızlı mod seçildi: daha az bellek, daha kısa süre."
_NEDEN_YUKSEK = "Yüksek kalite seçildi: güçlü bilgisayarda daha doğru çeviri ve eşleştirme."
_NEDEN_YUKSEK_UYGUN_DEGIL = ("Yüksek kalite bu bilgisayarda uygun değil (bellek yetersiz); "
                             "en uygun ayar kendiliğinden seçildi.")
_NEDEN_CEVIRI_KUCUK = ("Çeviride her bilgisayarda hızlı model kullanılıyor: ölçümlerde kalite farkı "
                       "görülmedi, süre belirgin kısalıyor.")
_NEDEN_HAKEM_GPU_TAM = ("Ekran kartı güçlü modeli rahat taşıyor; eşleştirmede güçlü model kullanılıyor.")
_NEDEN_HAKEM_GPU_RAM_BOL = ("Ekran kartı ve bellek güçlü model için yeterli; eşleştirmede güçlü model "
                            "kullanılıyor.")
_NEDEN_BELLEK_KORUMASI = "Boş bellek azaldığı için bu çalıştırmada hızlı moda geçildi."
_NEDEN_KURULU_DEGIL = "Seçilen model bu bilgisayarda kurulu değil; diğer modele geçildi."
_NEDEN_HIC_KURULU_DEGIL = ("Bu bilgisayarda iki model de kurulu görünmüyor; yerel yapay zekâ olmadan "
                           "devam edilecek.")
_NEDEN_DUSUK_HIZ = "Ölçülen hız düşük: hızlı mod önerilir."


@dataclass(frozen=True)
class ModelSecimi:
    """Seçim sonucu. ``ceviri``/``hakem`` model adı, ``neden`` kullanıcıya gösterilecek gerekçe,
    ``hizli_mod`` iki model de küçük (hızlı) modelken ``True``."""

    ceviri: str
    hakem: str
    neden: str
    hizli_mod: bool


# --------------------------------------------------------------------------- yardımcılar
def model_gb(model: str) -> float:
    """Modelin bellekte kapladığı yaklaşık alan (GB). Düşük bellek uyarısı için kullanılır."""
    return MODEL_GB_KUCUK if model == MODEL_KUCUK else MODEL_GB_BUYUK


def _vram(hw) -> float:
    return float(getattr(hw, "gpu_vram_gb", 0.0) or 0.0)


def _ram(hw) -> float:
    return float(getattr(hw, "ram_gb", 0.0) or 0.0)


def _gpu_var(hw) -> bool:
    """Ekran kartı var mı (``HardwareInfo.has_gpu`` varsa ona güven, yoksa ada + VRAM'e bak)."""
    has_gpu = getattr(hw, "has_gpu", None)
    if isinstance(has_gpu, bool):
        return has_gpu
    return bool(getattr(hw, "gpu_name", "")) and _vram(hw) > 0


def yuksek_kalite_uygun(hw) -> bool:
    """'Yüksek kalite' bu bilgisayarda izinli mi? İşlemcide yalnız RAM >= 20 GB ile."""
    if _gpu_var(hw) and _vram(hw) >= GPU_ESIK_VRAM_GB:
        return True
    return _ram(hw) >= YUKSEK_KALITE_MIN_RAM_GB


def _otomatik_secim(hw) -> tuple[str, str]:
    """Karar tablosunun otomatik satırları (HAKEM modeli): (model, gerekçe).

    Gerekçe yalnız büyük model seçildiğinde dolu döner; küçük modelde kullanıcıya ayrıca bir şey
    söylenmez (çeviri zaten her makinede hızlı modelde çalışıyor)."""
    if _gpu_var(hw):
        vram = _vram(hw)
        if vram >= GPU_TAM_VRAM_GB:
            return MODEL_BUYUK, _NEDEN_HAKEM_GPU_TAM
        if vram >= GPU_ESIK_VRAM_GB:
            if _ram(hw) >= TAM_RAM_GB:
                return MODEL_BUYUK, _NEDEN_HAKEM_GPU_RAM_BOL
    return MODEL_KUCUK, ""


def _kurulu_duzelt(model: str, mevcut: Optional[set[str]]) -> tuple[str, str]:
    """Kurulu olmayan seçimi diğer modele çevirir (D7m: çeviri ve hakem ayrı ayrı).

    Dönen ikinci değer: ``"ayni"`` (değişiklik yok / kurulu bilgisi yok), ``"degisti"`` (diğer modele
    geçildi), ``"yok"`` (ikisi de kurulu görünmüyor)."""
    if not mevcut or model in mevcut:
        return model, "ayni"
    digeri = MODEL_KUCUK if model == MODEL_BUYUK else MODEL_BUYUK
    if digeri in mevcut:
        return digeri, "degisti"
    return model, "yok"


def _tercih_normalle(tercih: str) -> str:
    t = str(tercih or "").strip().lower()
    if t in ("hızlı", "hizli", "fast"):
        return TERCIH_HIZLI
    if t in ("yüksek", "yuksek", "yüksek kalite", "yuksek kalite", "high"):
        return TERCIH_YUKSEK
    return TERCIH_OTOMATIK


def _kurulu_kumesi(kurulu: Optional[Iterable[str]]) -> Optional[set[str]]:
    """Kurulu model listesi -> küme; ``None`` verilirse ``None`` (kurulu bilgisi yok)."""
    if kurulu is None:
        return None
    return {str(m).strip() for m in kurulu if str(m or "").strip()}


# --------------------------------------------------------------------------- seçim
def sec(hw: "HardwareInfo", bos_ram_gb: Optional[float], tercih: str = TERCIH_OTOMATIK,
        kurulu: Optional[set[str]] = None,
        olculen_14b_tps: Optional[float] = None) -> ModelSecimi:
    """Donanıma, boş belleğe ve kullanıcı tercihine göre çeviri + hakem modelini seçer.

    ``hw``: ``sysinfo.HardwareInfo`` (ya da ``has_gpu``/``gpu_vram_gb``/``ram_gb`` alanlarını taşıyan nesne).
    ``bos_ram_gb``: boş fiziksel bellek (GB); ``None``/``0`` ise bilinmiyor sayılır ve bellek koruması
    uygulanmaz (yanlış uyarı verilmez). ``tercih``: ``"otomatik"`` (varsayılan), ``"hizli"``, ``"yuksek"``.
    ``kurulu``: kurulu model adları; ``None`` ise kurulu denetimi yapılmaz. ``olculen_14b_tps``: büyük modelin
    ölçülen hızı (token/sn); ``4`` altındaysa gerekçeye "hızlı mod önerilir" notu eklenir.

    Çeviri modeli KARAR 1'e göre (``otomatik``/``hizli``: her makinede küçük, ``yuksek``: donanım izin
    veriyorsa büyük), hakem modeli KARAR 2'ye göre (tablo; ``hizli``de küçük, ``yuksek`` + uygun donanımda
    büyük) seçilir.

    İstisna üretmez; bilinmeyen tercih otomatik sayılır.
    """
    t = _tercih_normalle(tercih)
    uygun = yuksek_kalite_uygun(hw)

    # --- çeviri modeli: KARAR 1 (D10 ölçümü sonrası: otomatik/hızlı her makinede küçük model).
    if t == TERCIH_HIZLI:
        ceviri, neden = MODEL_KUCUK, _NEDEN_HIZLI
    elif t == TERCIH_YUKSEK and uygun:
        ceviri, neden = MODEL_BUYUK, _NEDEN_YUKSEK
    elif t == TERCIH_YUKSEK:
        ceviri, neden = MODEL_KUCUK, f"{_NEDEN_YUKSEK_UYGUN_DEGIL} {_NEDEN_CEVIRI_KUCUK}"
    else:
        ceviri, neden = MODEL_KUCUK, _NEDEN_CEVIRI_KUCUK

    # --- hakem modeli: KARAR 2 ("hakem tabloya göre").
    if t == TERCIH_HIZLI:
        hakem = MODEL_KUCUK          # hızlı tercihte hakem de küçük (kullanıcı isteği)
    elif t == TERCIH_YUKSEK and uygun:
        hakem = MODEL_BUYUK          # "yüksek kalite" + izinli donanım: ikisi de büyük
    else:
        hakem, hakem_neden = _otomatik_secim(hw)
        if hakem_neden:
            neden = f"{neden} {hakem_neden}"

    # Çalışma anı koruması: büyük model seçilmiş ama boş bellek yetmiyorsa o model bu çalıştırmada küçük olur.
    try:
        bos = float(bos_ram_gb) if bos_ram_gb is not None else 0.0
    except (TypeError, ValueError):
        bos = 0.0
    if bos > 0 and bos < MODEL_GB_BUYUK + MODEL_RAM_PAYI_GB:
        koruma = False
        if ceviri == MODEL_BUYUK:
            ceviri, koruma = MODEL_KUCUK, True
        if hakem == MODEL_BUYUK:
            hakem, koruma = MODEL_KUCUK, True
        if koruma:
            neden = f"{neden} {_NEDEN_BELLEK_KORUMASI}"

    # Kurulu olmayan modele düşme: çeviri ve hakem AYRI AYRI değerlendirilir.
    mevcut = _kurulu_kumesi(kurulu)
    ceviri, ceviri_durum = _kurulu_duzelt(ceviri, mevcut)
    hakem, hakem_durum = _kurulu_duzelt(hakem, mevcut)
    durumlar = {ceviri_durum, hakem_durum}
    if "degisti" in durumlar:
        neden = f"{neden} {_NEDEN_KURULU_DEGIL}"
    elif "yok" in durumlar:
        neden = f"{neden} {_NEDEN_HIC_KURULU_DEGIL}"

    # Ölçüm geri bildirimi: büyük model yavaşsa "hızlı mod önerilir" notu (davranış değişmez).
    if MODEL_BUYUK in (ceviri, hakem) and olculen_14b_tps is not None:
        try:
            hiz = float(olculen_14b_tps)
        except (TypeError, ValueError):
            hiz = 0.0
        if 0 < hiz < DUSUK_HIZ_TPS:
            neden = f"{neden} {_NEDEN_DUSUK_HIZ}"

    return ModelSecimi(ceviri=ceviri, hakem=hakem, neden=neden,
                       hizli_mod=(ceviri == MODEL_KUCUK and hakem == MODEL_KUCUK))
