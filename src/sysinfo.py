"""Bilgisayarın donanımı + ölçülen çeviri hızı -> tahmini çeviri süresi.

Öncelik sırası:
  1. GERÇEK ÖLÇÜM: ``ollama_client.generate`` her çağrıda yanıttaki ``eval_count`` / ``eval_duration`` değerinden
     modelin "üretilen token/sn" hızını ``record_speed`` ile, ``prompt_eval_count`` / ``prompt_eval_duration``
     değerinden girdi (istem) işleme hızını ``record_prompt_speed`` ile kaydeder (yürüyen ortalama, ``perf.json``).
  2. Ölçüm yoksa DONANIM SINIFINA göre varsayılan hız (aşağıdaki sabitler).

Bu modül ağ erişimi yapmaz; yalnız yerel komutları (nvidia-smi, PowerShell/wmic) çalıştırır. Her sorgu hata verirse
sessizce yedek yola düşer; hiçbir koşulda istisna dışarı sızmaz.
"""

from __future__ import annotations

import json
import logging
import math
import os
import platform
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from src import plat
from src.plat import donanim, sistem, yollar

log = logging.getLogger("ekle.sysinfo")

# --------------------------------------------------------------------------- varsayımlar
# Referans "standart ofis bilgisayarı": 13th Gen Intel Core i7-1355U (10 çekirdek / 12 iş parçacığı), 16 GB RAM,
# ayrı ekran kartı yok. Model bu makinede işlemcide çalışır ve büyük model (14B, 4 bit ~9 GB) ~2,5 token/sn,
# küçük model (7B) ~4,9 token/sn üretir (D7j: varsayım modelin boyutuna göre değişir).
REF_CORES = 10
REF_CPU_TPS_BUYUK = 2.5
REF_CPU_TPS_KUCUK = 4.9
# Geriye uyum: eski ad, BÜYÜK (14B) modelin referans işlemci hızı.
REF_CPU_TOKENS_PER_SEC = REF_CPU_TPS_BUYUK
# Ayrı NVIDIA kartı: model tamamen kartın belleğine sığıyorsa (>= 12 GB) ~25 token/sn; kısmen sığıyorsa
# (6-11 GB, katmanların bir kısmı işlemcide) ~8 token/sn. 6 GB altı kart işlemci gibi sayılır.
GPU_FULL_VRAM_GB = 12.0
GPU_FULL_TOKENS_PER_SEC = 25.0
GPU_PARTIAL_VRAM_GB = 6.0
GPU_PARTIAL_TOKENS_PER_SEC = 8.0
# İşlemcide çalışırken hız çekirdek sayısıyla orantılı ölçeklenir (en çok 3 kat / en az 0,3 kat);
# RAM 12 GB altındaysa model belleğe sığmaz, disk kullanımı hızı yarıya indirir.
CPU_SCALE_MIN, CPU_SCALE_MAX = 0.3, 3.0
LOW_RAM_GB = 12.0
LOW_RAM_FACTOR = 0.5
# Bir sayfanın çevirisinde ortalama ~550 çıktı token'ı; girdi işleme (istem + sayfa metni) için sayfa başına ~900 token.
OUTPUT_TOKENS_PER_PAGE = 550
INPUT_TOKENS_PER_PAGE = 900
# Girdi süresi henüz ölçülmemişse donanım sınıfı varsayımı: ekran kartında (>= 6 GB) sayfa başına ~5 sn,
# işlemcide ~30 sn (girdi işleme işlemcide çıktı üretiminden çok daha pahalıdır).
INPUT_SEC_PER_PAGE_GPU = 5.0
INPUT_SEC_PER_PAGE_CPU = 30.0
# Geriye uyum: eski ad. Değeri ekran kartı varsayımıyla aynıdır.
INPUT_SEC_PER_PAGE = INPUT_SEC_PER_PAGE_GPU
# Modelin bellekte kapladığı yaklaşık alan (4 bit ağırlıklar) + modelle birlikte çalışmak için gereken boş pay.
MODEL_GB_BUYUK = 9.9    # qwen2.5:14b
MODEL_GB_KUCUK = 5.5    # qwen2.5:7b
MODEL_RAM_PAYI_GB = 2.0
DUSUK_BELLEK_UYARISI = ("Bu bilgisayarda boş bellek az; çeviri çok yavaş olabilir veya yarıda kalabilir. "
                        "Açık programları kapatıp yeniden deneyin.")
# Çok kısa çıktılar (kısa JSON kararları) hız ölçümünü bozar; bu kadar token'dan azı kaydedilmez.
MIN_SAMPLE_TOKENS = 20
_EMA_AFTER = 20      # bu örneğe kadar düz ortalama, sonra üstel yürüyen ortalama
_EMA_ALPHA = 0.1
_MAX_SAMPLES = 50


# --------------------------------------------------------------------------- donanım
@dataclass(frozen=True)
class HardwareInfo:
    cpu_name: str = ""
    cores: int = 0          # fiziksel çekirdek (bilinmiyorsa 0)
    threads: int = 0
    ram_gb: float = 0.0
    gpu_name: str = ""      # NVIDIA kartı yoksa ""
    gpu_vram_gb: float = 0.0

    @property
    def has_gpu(self) -> bool:
        return bool(self.gpu_name) and self.gpu_vram_gb > 0


def _run(args: list[str], timeout: float = 8.0) -> Optional[str]:
    """Yerel komutu çalıştırır; bulunamazsa/başarısızsa/zaman aşımında None (istisna yok)."""
    try:
        flags = sistem.gizli_surec_bayraklari()
        cp = subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=flags,
                            encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return None
    if cp.returncode != 0:
        return None
    return cp.stdout or ""


def _query_cpu_windows() -> dict:
    """{'name', 'cores', 'threads'}: önce PowerShell CIM (tek çağrı), olmazsa wmic. Başarısızsa {}."""
    out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                "Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors"
                " | ConvertTo-Json -Compress"])
    if out and out.strip():
        try:
            data = json.loads(out)
            rows = data if isinstance(data, list) else [data]
            return {"name": str(rows[0].get("Name", "")).strip(),
                    "cores": sum(int(r.get("NumberOfCores") or 0) for r in rows),
                    "threads": sum(int(r.get("NumberOfLogicalProcessors") or 0) for r in rows)}
        except Exception:  # noqa: BLE001
            pass
    out = _run(["wmic", "cpu", "get", "Name,NumberOfCores,NumberOfLogicalProcessors", "/format:list"])
    if out:
        vals: dict[str, list[str]] = {}
        for line in out.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                vals.setdefault(k.strip().lower(), []).append(v.strip())
        try:
            return {"name": (vals.get("name") or [""])[0],
                    "cores": sum(int(x) for x in vals.get("numberofcores", []) if x),
                    "threads": sum(int(x) for x in vals.get("numberoflogicalprocessors", []) if x)}
        except Exception:  # noqa: BLE001
            pass
    return {}


def _registry_cpu_name() -> str:
    if not plat.windows_mu():
        return ""
    return donanim.windows_kayit_cpu_adi()


def _ram_gb() -> float:
    """Toplam fiziksel bellek GB; okunamazsa 0.0 (mantık: src/plat/donanim.py)."""
    return donanim.toplam_ram_gb(_run)


def _avail_ram_gb() -> float:
    """Boş (kullanılabilir) fiziksel bellek GB; okunamazsa 0.0 (bilinmiyor)."""
    return donanim.bos_ram_gb(_run)


def _aktif_model_gb() -> float:
    """Aktif çeviri modelinin bellekte kapladığı yaklaşık alan (GB) — düşük bellek eşiği için.

    Model adı ``model_secimi`` üzerinden boyuta çevrilir; seçim/boyut belirlenemezse büyük model varsayımı
    (``MODEL_GB_BUYUK``) kullanılır, böylece uyarı yanlış yere susmaz."""
    try:
        from src.ai_local.model_secimi import model_gb

        return model_gb(_aktif_ceviri_modeli())
    except Exception:  # noqa: BLE001 - boyut belirlenemezse büyük model varsayımı
        return MODEL_GB_BUYUK


def memory_pressure_warning(model_gb: Optional[float] = None) -> str:
    """Boş fiziksel bellek, modelin kapladığı alandan ``MODEL_RAM_PAYI_GB`` azsa Türkçe uyarı; yoksa "".

    ``model_gb`` verilmezse AKTİF çeviri modelinin boyutu kullanılır (7B seçiliyken 5,5 GB, 14B'de 9,9 GB;
    D7k): böylece hızlı modelde gereksiz yere uyarı çıkmaz.
    Bellek okunamazsa (0.0) yanlış uyarı verilmez. Kullanıcıya gösterilecek metindir: teknik terim/model adı yok.
    """
    if model_gb is None:
        model_gb = _aktif_model_gb()
    bos = _avail_ram_gb()
    if bos <= 0.0:          # ölçüm yok -> uyarı yok
        return ""
    return DUSUK_BELLEK_UYARISI if bos < model_gb + MODEL_RAM_PAYI_GB else ""


def _nvidia_smi_path() -> Optional[str]:
    p = shutil.which("nvidia-smi")
    if p:
        return p
    for cand in donanim.nvidia_smi_adaylari():
        if Path(cand).exists():
            return cand
    return None


def _nvidia_gpu() -> tuple[str, float]:
    """(ad, VRAM GB) — en büyük belleğe sahip NVIDIA kartı; nvidia-smi yoksa/çalışmazsa ('', 0)."""
    exe = _nvidia_smi_path()
    if not exe:
        return "", 0.0
    out = _run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    best = ("", 0.0)
    for line in (out or "").splitlines():
        parts = [p.strip() for p in line.rsplit(",", 1)]
        if len(parts) != 2:
            continue
        try:
            gb = float(parts[1]) / 1024.0
        except ValueError:
            continue
        if gb > best[1]:
            best = (parts[0], round(gb, 1))
    return best


def detect_hardware() -> HardwareInfo:
    """Donanımı sorgular (yavaş olabilir: ~1 sn). Her adım hata verirse sessizce yedeğe düşer."""
    threads = os.cpu_count() or 0
    name, cores = "", 0
    if plat.windows_mu():
        q = _query_cpu_windows()
        name = q.get("name", "") or ""
        cores = int(q.get("cores", 0) or 0)
        threads = int(q.get("threads", 0) or 0) or threads
        if not name:
            name = _registry_cpu_name()
    elif plat.mac_mu():
        q = donanim.mac_cpu(_run)
        name = q.get("name", "") or ""
        cores = int(q.get("cores", 0) or 0)
        threads = int(q.get("threads", 0) or 0) or threads
    if not name:
        name = platform.processor() or ""
    if cores <= 0 and threads > 0:
        cores = max(1, threads // 2) if threads >= 4 else threads   # tahmin: SMT/çok iş parçacığı
    gpu, vram = _nvidia_gpu()
    return HardwareInfo(cpu_name=name, cores=cores, threads=threads, ram_gb=_ram_gb(),
                        gpu_name=gpu, gpu_vram_gb=vram)


_hw_cache: Optional[HardwareInfo] = None
_hw_lock = threading.Lock()


def hardware_profile(refresh: bool = False) -> HardwareInfo:
    global _hw_cache
    with _hw_lock:
        if _hw_cache is None or refresh:
            try:
                _hw_cache = detect_hardware()
            except Exception:  # noqa: BLE001
                log.exception("Donanım bilgisi alınamadı")
                _hw_cache = HardwareInfo(threads=os.cpu_count() or 0)
        return _hw_cache


def _kucuk_model_mi(model: Optional[str]) -> bool:
    """Model adı KÜÇÜK (7B) sınıfa mı ait (D7j). Ad verilmezse/tanınmıyorsa büyük (14B) varsayımı geçerlidir.

    Karşılaştırma ``model_secimi.MODEL_KUCUK`` ile yapılır; sabit okunamazsa ad üzerinden ("7b") bakılır."""
    if not model:
        return False
    ad = str(model).strip().casefold()
    try:
        from src.ai_local.model_secimi import MODEL_KUCUK

        if ad == str(MODEL_KUCUK).strip().casefold():
            return True
    except Exception:  # noqa: BLE001 - sabit okunamazsa ad üzerinden karar verilir
        pass
    return "7b" in ad


def _ref_cpu_tps(model: Optional[str]) -> float:
    """Referans işlemcide modelin boyutuna göre beklenen üretim hızı (token/sn)."""
    return REF_CPU_TPS_KUCUK if _kucuk_model_mi(model) else REF_CPU_TPS_BUYUK


def default_tokens_per_sec(info: HardwareInfo, model: Optional[str] = None) -> float:
    """Ölçüm yokken donanım sınıfına ve modelin boyutuna göre çeviri modelinin tahmini üretim hızı (token/sn).

    Ekran kartı varsayımları modelden bağımsızdır (model karta sığıyorsa hız kartla sınırlı). İşlemcide referans
    makinede ölçülen hız kullanılır: büyük model (14B) ``REF_CPU_TPS_BUYUK``, küçük model (7B) ``REF_CPU_TPS_KUCUK``.
    ``model`` verilmezse ya da tanınmıyorsa büyük (14B) varsayımı geçerlidir."""
    if info.has_gpu and info.gpu_vram_gb >= GPU_FULL_VRAM_GB:
        return GPU_FULL_TOKENS_PER_SEC
    if info.has_gpu and info.gpu_vram_gb >= GPU_PARTIAL_VRAM_GB:
        return GPU_PARTIAL_TOKENS_PER_SEC
    cores = info.cores or info.threads or REF_CORES
    scale = min(max(cores / REF_CORES, CPU_SCALE_MIN), CPU_SCALE_MAX)
    tps = _ref_cpu_tps(model) * scale
    if 0 < info.ram_gb < LOW_RAM_GB:
        tps *= LOW_RAM_FACTOR
    return tps


# --------------------------------------------------------------------------- ölçüm kaydı (perf.json)
_perf_lock = threading.Lock()


def perf_file() -> Path:
    """Kalıcı hız ölçümü dosyası. Kurulu sürümde %LOCALAPPDATA%\\EKLE\\perf.json, geliştirmede logs\\perf.json
    (src/logging_setup.py ile aynı dizin mantığı). ``EKLE_PERF_FILE`` ortam değişkeni geçersiz kılar (testler)."""
    env = os.environ.get("EKLE_PERF_FILE")
    if env:
        return Path(env)
    from src import logging_setup

    if getattr(sys, "frozen", False):
        return yollar.donmus_perf_dosyasi(logging_setup.LOG_DIR)
    return logging_setup.LOG_DIR / "perf.json"


def _load_perf() -> dict:
    try:
        data = json.loads(perf_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _record_average(alan: str, ornek_alan: str, model: str,
                    eval_count: Optional[int], eval_duration_ns: Optional[float]) -> None:
    """Bir hız ölçümünü (token/sn) modelin ilgili yürüyen ortalamasına katar.

    ``alan``/``ornek_alan``: perf.json içindeki alan adları (``tps``/``samples`` ya da ``prompt_tps``/``prompt_samples``).
    Aynı modelin diğer alanları korunur (eski perf.json dosyaları da bozulmaz). Hata olursa sessiz."""
    try:
        if not model or not eval_count or not eval_duration_ns:
            return
        if eval_count < MIN_SAMPLE_TOKENS or eval_duration_ns <= 0:
            return
        tps = eval_count / (eval_duration_ns / 1e9)
        if not math.isfinite(tps) or tps <= 0:
            return
        with _perf_lock:
            data = _load_perf()
            models = data.setdefault("models", {})
            cur = dict(models.get(model) or {})   # diğer ölçüm alanları korunur
            n = int(cur.get(ornek_alan, 0))
            old = float(cur.get(alan, 0.0))
            if n <= 0 or old <= 0:
                new, n = tps, 1
            elif n < _EMA_AFTER:
                new, n = (old * n + tps) / (n + 1), n + 1
            else:
                new, n = old * (1 - _EMA_ALPHA) + tps * _EMA_ALPHA, min(n + 1, _MAX_SAMPLES)
            cur[alan] = round(new, 3)
            cur[ornek_alan] = n
            models[model] = cur
            p = perf_file()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, p)
    except Exception:  # noqa: BLE001
        log.debug("Hız ölçümü kaydedilemedi", exc_info=True)


def record_speed(model: str, eval_count: Optional[int], eval_duration_ns: Optional[float]) -> None:
    """Bir üretim çağrısının ÇIKTI hızını (token/sn) modelin yürüyen ortalamasına katar. Hata olursa sessiz."""
    _record_average("tps", "samples", model, eval_count, eval_duration_ns)


def record_prompt_speed(model: str, prompt_eval_count: Optional[int],
                        prompt_eval_duration_ns: Optional[float]) -> None:
    """Bir çağrının GİRDİ (istem) işleme hızını (token/sn) modelin yürüyen ortalamasına katar.

    Aynı yürüyen ortalama ve aynı alt sınır kuralı geçerli; ``record_speed`` ile aynı ``models[model]``
    sözlüğüne ``prompt_tps``/``prompt_samples`` alanlarını yazar (diğer alanlar korunur). Hata olursa sessiz."""
    _record_average("prompt_tps", "prompt_samples", model, prompt_eval_count, prompt_eval_duration_ns)


def _aktif_ceviri_modeli() -> str:
    """Süre tahmininde varsayılan model: donanıma göre seçilen AKTİF çeviri modeli.

    ``ollama_client`` modülü ``sysinfo``'yu içe aktardığı için döngüsel içe aktarmayı önlemek üzere içe
    aktarma fonksiyon içinde yapılır. Seçim yapılamazsa (donanım/Ollama hatası) sabit ``TRANSLATION_MODEL``'e
    düşülür; böylece tahmin hiçbir zaman istisna ile kesilmez."""
    try:
        from src.ai_local.ollama_client import active_translation_model

        model = active_translation_model()
        if isinstance(model, str) and model.strip():
            return model
    except Exception as exc:  # noqa: BLE001 - seçim başarısızsa sabit model
        log.warning("Aktif çeviri modeli belirlenemedi (%s); sabit model kullanılıyor.", exc)
    from src.ai_local.ollama_client import TRANSLATION_MODEL

    return TRANSLATION_MODEL


def _measured(model: Optional[str], alan: str) -> Optional[float]:
    if model is None:
        model = _aktif_ceviri_modeli()
    with _perf_lock:
        cur = (_load_perf().get("models") or {}).get(model)
    try:
        v = float(cur[alan]) if cur else 0.0
    except (KeyError, TypeError, ValueError):
        v = 0.0
    return v if v > 0 else None


def measured_tokens_per_sec(model: Optional[str] = None) -> Optional[float]:
    """Modelin ölçülmüş ortalama ÇIKTI hızı (token/sn); ölçüm yoksa None.

    ``model`` verilmezse bu bilgisayar için seçilmiş AKTİF çeviri modeli kullanılır (bkz. ``_aktif_ceviri_modeli``)."""
    return _measured(model, "tps")


def measured_prompt_tokens_per_sec(model: Optional[str] = None) -> Optional[float]:
    """Modelin ölçülmüş ortalama GİRDİ (istem) işleme hızı (token/sn); ölçüm yoksa None.

    ``model`` verilmezse aktif çeviri modeli kullanılır."""
    return _measured(model, "prompt_tps")


# --------------------------------------------------------------------------- tahmin
@dataclass(frozen=True)
class TranslationEstimate:
    minutes: int            # yukarı yuvarlanmış; sayfa yoksa 0
    measured: bool          # True: bu bilgisayarda ölçülen ÇIKTI hızından; False: donanım sınıfı varsayımı
    tokens_per_sec: float
    prompt_tokens_per_sec: Optional[float] = None   # ölçülen girdi (istem) hızı; yoksa None
    gpu: bool = False                              # girdi varsayımı ekran kartı sınıfı mı

    @property
    def seconds_per_page(self) -> float:
        return seconds_per_page(self.tokens_per_sec, self.prompt_tokens_per_sec, gpu=self.gpu)


def is_gpu_class(info: HardwareInfo) -> bool:
    """Girdi süresi varsayımında ekran kartı sınıfı sayılan donanım (>= 6 GB kart)."""
    return bool(info.has_gpu and info.gpu_vram_gb >= GPU_PARTIAL_VRAM_GB)


def input_sec_per_page(prompt_tps: Optional[float] = None, gpu: bool = False) -> float:
    """Sayfa başına girdi işleme süresi (sn): girdi hızı ölçüldüyse ``INPUT_TOKENS_PER_PAGE / prompt_tps``,
    yoksa donanım sınıfı varsayımı (ekran kartı / işlemci)."""
    if prompt_tps is not None and prompt_tps > 0:
        return INPUT_TOKENS_PER_PAGE / max(prompt_tps, 0.1)
    return INPUT_SEC_PER_PAGE_GPU if gpu else INPUT_SEC_PER_PAGE_CPU


def seconds_per_page(tokens_per_sec: float, prompt_tps: Optional[float] = None, gpu: bool = False) -> float:
    """Sayfa başına toplam süre: çıktı üretimi + girdi işleme (bkz. ``input_sec_per_page``)."""
    return OUTPUT_TOKENS_PER_PAGE / max(tokens_per_sec, 0.1) + input_sec_per_page(prompt_tps, gpu)


def estimate_translation(pages: int, model: Optional[str] = None,
                         info: Optional[HardwareInfo] = None) -> TranslationEstimate:
    """``pages`` sayfalık çeviri için tahmini süre.

    ``model`` verilmezse bu bilgisayar için seçilmiş AKTİF çeviri modeli kullanılır (hem ölçüm hem varsayım
    aynı modelden). Çıktı hızı: bu bilgisayardaki ölçüm varsa o, yoksa donanım sınıfına VE modelin boyutuna göre
    varsayım (D7j: işlemcide 14B ~2,5 / 7B ~4,9 token/sn). Girdi süresi: ölçülen girdi hızı varsa
    ``INPUT_TOKENS_PER_PAGE / prompt_tps``, yoksa donanım sınıfı varsayımı (GPU 5 sn / CPU 30 sn)."""
    if model is None:
        model = _aktif_ceviri_modeli()
    tps = measured_tokens_per_sec(model)
    measured = tps is not None
    prompt_tps = measured_prompt_tokens_per_sec(model)
    # Donanım sınıfı yalnız gerekiyorsa sorgulanır (ölçüm varsa gereksiz alt süreç çağrısı yapılmaz).
    if info is None and (tps is None or prompt_tps is None):
        info = hardware_profile()
    gpu = is_gpu_class(info) if info is not None else False
    if tps is None:
        tps = default_tokens_per_sec(info, model) if info is not None else _ref_cpu_tps(model)
    minutes = math.ceil(pages * seconds_per_page(tps, prompt_tps, gpu=gpu) / 60) if pages > 0 else 0
    return TranslationEstimate(minutes=minutes, measured=measured, tokens_per_sec=tps,
                               prompt_tokens_per_sec=prompt_tps, gpu=gpu)


def format_minutes(minutes: int) -> str:
    """'~4 dk' / '~1 sa 20 dk' için süre metni (~ işareti olmadan): '4 dk', '1 sa 20 dk'."""
    minutes = max(int(minutes), 1)
    if minutes < 60:
        return f"{minutes} dk"
    h, m = divmod(minutes, 60)
    return f"{h} sa" + (f" {m} dk" if m else "")
