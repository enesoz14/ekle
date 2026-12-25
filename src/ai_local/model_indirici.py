"""Yapay zekâ modellerinin (Ollama) ilk açılışta indirilmesi — Qt'siz, test edilebilir.

Kurulum sihirbazı yalnız Ollama'yı kurar; modelleri EKLE ilk açılışta kendisi indirir (``EKLE.exe
--yz-model-tercihi buyuk|kucuk`` ile bildirilen tercihe göre). Bu modül HTTP isteği ATMAZ: yalnız
``ollama_client`` (tek Ollama erişim noktası) çağrılır; Ollama sunucusu kapalıysa bulunan ``ollama.exe``
PENCERESİZ ``serve`` ile başlatılır (``ollama app.exe`` ASLA başlatılmaz; kullanıcıya Ollama penceresi açılmaz).
"""
from __future__ import annotations

import logging
import math
import subprocess
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional

from src import ayarlar
from src.ai_local import ollama_client
from src.plat import sistem, tur, yollar

log = logging.getLogger("ekle.llm")

#: Modellerin yaklaşık indirme boyutu (GB, ondalık). Gerçek boyut indirme sırasında Ollama'dan gelir.
YAKLASIK_GB: dict[str, float] = {
    ollama_client.ANALYSIS_MODEL: 4.7,       # qwen2.5:7b
    ollama_client.DEFAULT_EMBED_MODEL: 1.2,  # bge-m3
    ollama_client.TRANSLATION_MODEL: 9.0,    # qwen2.5:14b (isteğe bağlı, güçlü model)
}
_BILINMEYEN_GB = 1.0
_GB = 1_000_000_000
HIZ_PENCERESI_SN = 15.0          # hız = son bu kadar saniyenin ortalaması
BEKLEME_ARALIGI = 0.5            # sunucu hazır mı yoklaması (sn)
DENEME_ARASI_BEKLEME = 2.0       # başarısız indirme sonrası yeniden denemeden önce (sn)
DETACHED_PROCESS = 0x00000008    # Windows: konsola bağlı olmayan süreç

_saat = time.monotonic           # hız ölçümü saati; testler sahte saat verir

#: Alt süreç arka planda çalışan tek ``ollama serve``; testler Popen'i değiştirir.
_Popen = subprocess.Popen
#: EKLE'nin kendi başlattığı sunucu; yalnız bu süreç yeniden başlatılabilir (kullanıcının Ollama'sına dokunulmaz).
_sunucu_sureci = None

IndirmeIptal = ollama_client.OllamaIndirmeIptal


class IndirmeHatasi(RuntimeError):
    """Model indirilemedi; mesaj kullanıcıya gösterilebilir (Türkçe)."""


@dataclass(frozen=True)
class IndirmeDurumu:
    """İndirme ilerlemesi (arayüze gider). Bayt değerleri ondalık (1 GB = 10^9 bayt)."""

    model: str
    sira: int                      # 1 tabanlı
    model_sayisi: int
    model_yuzde: float             # 0-100, o modelin
    genel_yuzde: float             # 0-100, tüm modellerin
    indirilen_bayt: int
    toplam_bayt: int               # tahmini: biten/sürenler için gerçek, sıradakiler için YAKLASIK_GB
    kalan_sn: Optional[float]      # hız bilinmiyorsa None
    metin: str


def gerekli_modeller() -> list[str]:
    """Bu kurulumda gerekli modeller: analiz + gömme; kullanıcı güçlü modeli seçtiyse çeviri/hakem (14B) de."""
    modeller = [ollama_client.ANALYSIS_MODEL, ollama_client.DEFAULT_EMBED_MODEL]
    if ayarlar.oku().get("yz_buyuk_model") is True:
        modeller.append(ollama_client.TRANSLATION_MODEL)
    return modeller


def eksik_modeller(modeller: Optional[list[str]] = None) -> list[str]:
    """``modeller`` (verilmezse ``gerekli_modeller()``) içinden Ollama'da kurulu OLMAYANLAR."""
    adaylar = list(gerekli_modeller() if modeller is None else modeller)
    return [m for m in adaylar if not ollama_client.model_available(m)]


def toplam_gb(modeller: list[str]) -> float:
    """Modellerin yaklaşık toplam indirme boyutu (GB)."""
    return float(sum(YAKLASIK_GB.get(m, _BILINMEYEN_GB) for m in modeller))


# --------------------------------------------------------------------------- Ollama sunucusu
def _surec_bayraklari() -> dict:
    """Pencere açmayan, ana süreçten bağımsız başlatma bayrakları (Popen anahtar sözcükleri)."""
    if tur() == "windows":
        return {"creationflags": sistem.gizli_surec_bayraklari() | DETACHED_PROCESS}
    return {"start_new_session": True}


def sunucuyu_hazirla(bekle_sn: float = 60) -> bool:
    """Ollama yanıt veriyorsa True. Vermiyorsa ve ``ollama`` ikilisi bulunursa ``ollama serve``'i penceresiz
    başlatır ve ``bekle_sn`` kadar yanıt bekler. İkili yoksa/başlatılamazsa/yanıt gelmezse False."""
    global _sunucu_sureci
    if ollama_client.is_available(taze=True):
        return True
    ikili = next((p for p in yollar.ollama_ikili_adaylari() if p.is_file()), None)
    if ikili is None:
        log.info("Ollama kapalı ve ikilisi bulunamadı; sunucu başlatılamadı.")
        return False
    try:
        _sunucu_sureci = _Popen([str(ikili), "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, close_fds=True, **_surec_bayraklari())
    except (OSError, ValueError) as exc:
        log.warning("Ollama sunucusu başlatılamadı: %s", exc)
        return False
    log.info("Ollama sunucusu arka planda başlatıldı (%s)", ikili.name)
    bitis = time.monotonic() + max(0.0, float(bekle_sn))
    while True:
        if ollama_client.is_available(taze=True):
            return True
        if time.monotonic() >= bitis:
            return False
        time.sleep(BEKLEME_ARALIGI)


def _takilan_sunucuyu_kapat() -> None:
    """İndirme yanıtsız kaldıysa EKLE'nin başlattığı sunucuyu kapatır; ``sunucuyu_hazirla`` yenisini açar.

    Korumalı Alan'da (25.12.2026) takılan sunucu sonraki istekleri de yanıtsız bıraktı, yani "Yeniden dene" işe
    yaramıyordu; yeni sunucuda indirme başladı. (Oradaki takılma sanal ekran kartına bağlıydı.) Yarım inen dosya
    kaldığı yerden sürer."""
    global _sunucu_sureci
    surec, _sunucu_sureci = _sunucu_sureci, None
    if surec is None or surec.poll() is not None:
        return
    log.info("İndirme yanıtsız kaldı; EKLE'nin başlattığı Ollama sunucusu yeniden başlatılıyor.")
    try:
        surec.terminate()
        surec.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("Ollama sunucusu kapatılamadı: %s", exc)


# --------------------------------------------------------------------------- süre/hız
class HizOlcer:
    """Son ``pencere_sn`` saniyedeki bayt artışından kayan ortalama hız (bayt/sn) hesaplar."""

    def __init__(self, pencere_sn: float = HIZ_PENCERESI_SN, saat: Optional[Callable[[], float]] = None) -> None:
        self._pencere = float(pencere_sn)
        self._saat = saat or (lambda: _saat())      # modül düzeyindeki `_saat` çağrı anında okunur (testler değiştirir)
        self._ornekler: deque[tuple[float, int]] = deque()

    def sifirla(self) -> None:
        self._ornekler.clear()

    def ekle(self, bayt: int) -> None:
        simdi = self._saat()
        self._ornekler.append((simdi, int(bayt)))
        # Pencerenin dışına çıkanları at; ama pencereyi kapsayan en son eski örneği tut (ortalama için başlangıç).
        while len(self._ornekler) > 2 and simdi - self._ornekler[1][0] >= self._pencere:
            self._ornekler.popleft()

    def hiz(self) -> Optional[float]:
        """Bayt/sn; en az ~1 sn'lik ölçüm ve pozitif artış yoksa None."""
        if len(self._ornekler) < 2:
            return None
        t0, b0 = self._ornekler[0]
        t1, b1 = self._ornekler[-1]
        if t1 - t0 < 1.0 or b1 <= b0:
            return None
        return (b1 - b0) / (t1 - t0)


def kalan_sure_metni(sn: Optional[float]) -> str:
    """Kalan süreyi okunur Türkçe metne çevirir; bilinmiyorsa boş."""
    if sn is None:
        return ""
    if sn < 60:
        return "1 dakikadan az kaldı"
    dk = math.ceil(sn / 60)
    if dk > 90:
        sa, kalan = divmod(dk, 60)
        return f"yaklaşık {sa} sa {kalan} dk kaldı" if kalan else f"yaklaşık {sa} sa kaldı"
    return f"yaklaşık {dk} dk kaldı"


# --------------------------------------------------------------------------- indirme
def _model_toplami(model: str, gorulen: int) -> int:
    """Modelin tahmini toplam baytı: Ollama'dan gelen gerçek toplam yeterince büyükse o; değilse (katmanların
    hepsi henüz bildirilmediyse) yaklaşık boyut."""
    tahmin = int(YAKLASIK_GB.get(model, _BILINMEYEN_GB) * _GB)
    if gorulen >= tahmin * 0.5:
        return int(gorulen)
    return max(int(gorulen), tahmin)


def _hata_metni(model: str, hata: Exception) -> str:
    if isinstance(hata, ollama_client.OllamaIndirmeHatasi):
        return str(hata)
    return (f"{model} indirilemedi: Ollama'ya ulaşılamadı ya da bağlantı kesildi. İnternet bağlantınızı "
            "denetleyip yeniden deneyin.")


def indir(modeller: list[str], ilerleme_cb: Optional[Callable[[IndirmeDurumu], None]], iptal=None,
          deneme: int = 3) -> None:
    """Modelleri sırayla indirir. Her modelde hata olursa Ollama sunucusu hazırlanıp yeniden denenir (Ollama
    kısmi indirmeyi kaldığı yerden sürdürür). İptalde ``IndirmeIptal``; başarısızlıkta Türkçe mesajlı
    ``IndirmeHatasi`` fırlatılır. ``ilerleme_cb`` her ilerleme satırında ``IndirmeDurumu`` ile çağrılır."""
    liste = list(modeller)
    n = len(liste)
    deneme = max(1, int(deneme))
    olcer = HizOlcer()
    biten_bayt = 0                 # tamamlanmış modellerin gerçek toplamı

    for i, model in enumerate(liste):
        sira = i + 1
        bekleyen = sum(int(YAKLASIK_GB.get(m, _BILINMEYEN_GB) * _GB) for m in liste[i + 1:])
        son = {"indirilen": 0, "toplam": 0}

        def bildir(indirilen: int, toplam: int, durum: str, *, _model=model, _sira=sira,
                   _bekleyen=bekleyen, _biten=biten_bayt, _son=son) -> None:
            _son["indirilen"], _son["toplam"] = int(indirilen), int(toplam)
            model_toplam = max(_model_toplami(_model, int(toplam)), 1)
            model_yuzde = min(100.0, 100.0 * indirilen / model_toplam)
            genel_indirilen = _biten + int(indirilen)
            genel_toplam = _biten + model_toplam + _bekleyen
            genel_yuzde = min(100.0, 100.0 * genel_indirilen / max(genel_toplam, 1))
            if indirilen > 0:                  # ilk pozitif satır ölçüm başlangıcıdır (kaldığı yerden sürmede sıçrama)
                olcer.ekle(genel_indirilen)
            hiz = olcer.hiz()
            kalan = (genel_toplam - genel_indirilen) / hiz if hiz else None
            metin = f"{_model} ({_sira}/{n}) · %{model_yuzde:.0f}"
            sure = kalan_sure_metni(kalan)
            if sure:
                metin += f" · {sure}"
            if ilerleme_cb is not None:
                ilerleme_cb(IndirmeDurumu(_model, _sira, n, model_yuzde, genel_yuzde, genel_indirilen,
                                          genel_toplam, kalan, metin))

        son_hata: Optional[Exception] = None
        for girisim in range(deneme):
            if iptal is not None and iptal.is_set():
                raise IndirmeIptal("İndirme iptal edildi.")
            olcer.sifirla()
            try:
                ollama_client.pull(model, bildir, iptal)
                son_hata = None
                break
            except IndirmeIptal:
                raise
            except ollama_client.OllamaIndirmeHatasi as exc:
                if exc.kalici:
                    raise IndirmeHatasi(str(exc)) from exc
                son_hata = exc
            except ollama_client.OllamaUnavailableError as exc:
                son_hata = exc
            log.warning("%s indirme denemesi %d/%d başarısız: %s", model, girisim + 1, deneme, son_hata)
            if isinstance(son_hata, ollama_client.OllamaTimeoutError):
                _takilan_sunucuyu_kapat()      # son denemede de: "Yeniden dene" yeni sunucuyla başlasın
            if girisim + 1 < deneme:
                sunucuyu_hazirla()
                _bekle(iptal, DENEME_ARASI_BEKLEME)
        if son_hata is not None:
            raise IndirmeHatasi(_hata_metni(model, son_hata)) from son_hata
        biten_bayt += son["toplam"] if son["toplam"] else _model_toplami(model, 0)


def _bekle(iptal, sn: float) -> None:
    """Yeniden denemeden önce kısa bekleme; iptal gelirse hemen çıkar."""
    if iptal is not None and hasattr(iptal, "wait"):
        iptal.wait(sn)
    else:
        time.sleep(sn)
