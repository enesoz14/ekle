"""Ollama (127.0.0.1:11434) için TEK erişim noktası: generate / generate_json / embed + durum.

Gizlilik: yalnızca localhost / 127.0.0.1 / ::1 adreslerine izin verilir. Ortam proxy ayarları
(HTTP_PROXY vb.) kasıtlı olarak yok sayılır; hiçbir veri başka bir sunucuya gitmez.

Bağlantı kurulamaz, zaman aşımı olur, HTTP hatası döner (ör. model indirilmemiş: 404) ya da
yanıt bozuksa ``OllamaUnavailableError`` fırlatılır; çağıranlar regex/kural tabanlı yedeğe düşer.

Bağlantı hiç kurulamazsa (Ollama kurulu ya da açık değil) sonraki istekler bir süre ağa çıkmadan aynı hatayı verir;
``is_available(taze=True)`` bu korumayı atlar ve başarılı olursa kaldırır.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from typing import Any, Optional
from urllib.parse import urlparse

import requests

from src import plat, sysinfo
from src.ai_local import model_secimi
from src.plat import donanim

log = logging.getLogger("ekle.llm")

# Ad yerine IP: Windows'ta "localhost" önce ::1, sonra 127.0.0.1 denenir ve kapalı bağlantı noktasında bekleme ikiye
# katlanır.
DEFAULT_BASE_URL = "http://127.0.0.1:11434"
# Analiz/sınıflandırma küçük modelle (4 GB VRAM'e büyük ölçüde sığar), çeviri büyük modelle yapılır.
ANALYSIS_MODEL = "qwen2.5:7b"
TRANSLATION_MODEL = "qwen2.5:14b"
DEFAULT_MODEL = ANALYSIS_MODEL
# Az sayıda ama kritik evet/hayır kararı (sayfa ayırma, eşleşme hakemliği): doğruluk için büyük model.
VERIFY_MODEL = TRANSLATION_MODEL
DEFAULT_EMBED_MODEL = "bge-m3"
DEFAULT_TIMEOUT = 300.0
# Modeli adımlar arasında bellekte tut (Ollama varsayılanı 5 dk; yeniden yükleme saniyeler sürer).
KEEP_ALIVE = "30m"
_ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}

_session = requests.Session()
_session.trust_env = False  # proxy / ortam değişkenlerini kullanma


class OllamaUnavailableError(RuntimeError):
    """Ollama'ya erişilemiyor (bağlantı, zaman aşımı, model yok, geçersiz yanıt)."""


class OllamaTimeoutError(OllamaUnavailableError):
    """İstek zaman aşımına uğradı (bağlantı kuruldu ama yanıt gelmedi). Alt sınıf olduğundan mevcut
    ``except OllamaUnavailableError`` yakalayıcıları aynen çalışır."""


class OllamaIlkParcaZamanAsimiError(OllamaTimeoutError):
    """Metin üretiminde İLK yanıt parçası (model yükleme + istem işleme dahil) beklenen sürede gelmedi.
    Düz toplam-süre aşımından ayrılır: yalnız bu durumda öbür modeller boşaltılıp bir kez yeniden denenir."""


class EmbedDevreKesiciAcikError(OllamaTimeoutError):
    """Gömme devre kesicisi açık: bu oturumda gömme art arda yanıtsız kaldığı için istek hiç atılmadı."""


class UretimDevreKesiciAcikError(OllamaTimeoutError):
    """Metin üretimi devre kesicisi açık: bu model art arda yanıtsız kaldığı için istek hiç atılmadı."""


def validate_base_url(base_url: str) -> str:
    """Yalnızca yerel adresleri kabul eder; aksi halde ValueError."""
    parsed = urlparse(base_url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in _ALLOWED_HOSTS:
        raise ValueError(f"Yalnızca localhost'a izin verilir: {base_url!r}")
    return base_url.rstrip("/")


class UretimSuresi(float):
    """Metin üretimi isteğinin süre bilgisi: float değeri TOPLAM süredir (eski ``timeout`` anlamı), ``ilk_parca``
    ise ilk yanıt parçası için en uzun bekleme (ve sonraki parçalar arası en uzun duraksama).

    ``_http``'nin imzası (ve testlerdeki sahteleri) değişmesin diye süre bilgisi ``timeout`` argümanında taşınır;
    sıradan bir float gibi davranır. Gerçek ``_http`` bunu görünce isteği akışlı yapar (bkz. ``_http_uretim_akis``)."""

    ilk_parca: float

    def __new__(cls, toplam: float, ilk_parca: float) -> "UretimSuresi":
        nesne = super().__new__(cls, toplam)
        nesne.ilk_parca = float(ilk_parca)
        return nesne


_BAGLANTI_ZAMAN_ASIMI = 10.0     # akışlı üretimde TCP bağlantısı için üst sınır (localhost'ta anlıktır)


# --------------------------------------------------------------------------- bağlantı reddi koruması
# Windows'ta kapalı bir yerel bağlantı noktasına bağlanma denemesi ~2 sn sürer; Ollama yokken analiz boyunca onlarca
# istek bunu yineliyordu. Bağlantı KURULAMAZSA (okuma zaman aşımı ve HTTP hatası sayılmaz) sonraki istekler bu süre
# boyunca ağa çıkmaz; süre dolunca tek istek denenir, bağlanırsa koruma kalkar.
BAGLANTI_KORUMA_SURESI = 30.0
_baglanti_kilit = threading.Lock()
_baglanti_engeli: dict[str, dict[str, Any]] = {}   # taban adres -> {"an": son ret anı, "deneniyor": bool}


def baglanti_korumasi_sifirla() -> None:
    """Korumayı kaldırır (testler için)."""
    with _baglanti_kilit:
        _baglanti_engeli.clear()


def erisilemiyor(base_url: str = DEFAULT_BASE_URL) -> bool:
    """Koruma şu an istekleri ağa çıkarmıyor mu? (İstek atmaz.)"""
    with _baglanti_kilit:
        kayit = _baglanti_engeli.get(base_url.rstrip("/"))
        return bool(kayit) and (kayit["deneniyor"] or time.monotonic() - kayit["an"] < BAGLANTI_KORUMA_SURESI)


def _baglanti_kurulamadi_mi(exc: BaseException) -> bool:
    """Hata TCP bağlantısı kurulurken mi oluştu? (Kurulmuş bağlantının kopması ve okuma zaman aşımı değil.)"""
    if isinstance(exc, requests.ConnectTimeout):
        return True
    if not isinstance(exc, requests.ConnectionError) or not exc.args:
        return False
    neden = getattr(exc.args[0], "reason", exc.args[0])
    return type(neden).__name__ in {"NewConnectionError", "ConnectTimeoutError", "NameResolutionError"}


def _istek(method: str, url: str, taze: bool = False, **kw: Any) -> Any:
    """``_session.request`` + bağlantı reddi koruması. ``taze=True`` korumayı atlayıp gerçekten dener."""
    adres = url.split("/api/", 1)[0]
    with _baglanti_kilit:
        kayit = _baglanti_engeli.get(adres)
        if kayit is not None and not taze:
            if kayit["deneniyor"] or time.monotonic() - kayit["an"] < BAGLANTI_KORUMA_SURESI:
                raise OllamaUnavailableError("Ollama'ya bağlanılamadı (kısa süre önce de bağlanılamamıştı).")
            kayit["deneniyor"] = True       # süre doldu: yalnız bu istek dener
    reddedildi = False
    try:
        return _session.request(method, url, **kw)
    except requests.RequestException as exc:
        reddedildi = _baglanti_kurulamadi_mi(exc)
        raise
    finally:
        with _baglanti_kilit:
            if not reddedildi:
                _baglanti_engeli.pop(adres, None)
            else:
                if adres not in _baglanti_engeli:
                    log.info("Ollama'ya bağlanılamıyor; %.0f sn boyunca yeniden denenmeyecek.",
                             BAGLANTI_KORUMA_SURESI)
                _baglanti_engeli[adres] = {"an": time.monotonic(), "deneniyor": False}


class _TazeSure(float):
    """Korumayı atlayan yoklamanın zaman aşımı. ``_http`` imzası (ve sahteleri) değişmesin diye bilgi burada taşınır."""


def _okuma_zaman_asimi_mi(exc: BaseException) -> bool:
    """``requests`` akış okurken urllib3'ün ReadTimeoutError'unu ConnectionError içine sarar; bunu ayırt eder."""
    if isinstance(exc, requests.Timeout):
        return True
    for a in getattr(exc, "args", ()):
        # urllib3 doğrudan içe aktarılmaz (ağ modülü izin listesi: yalnız requests); sınıf adıyla tanınır.
        if type(a).__name__ == "ReadTimeoutError":
            return True
    return "read timed out" in str(exc).lower()


def _http_uretim_akis(url: str, json_body: dict, toplam: float, ilk_parca: float) -> dict:
    """``/api/generate`` isteğini ``stream: true`` ile yapar, parçaları birleştirip akışsız yanıtın birebir aynısı olan
    TEK bir sözlük döndürür (response, logprobs, done_reason, eval/prompt_eval sayaçları, süreler).

    Zaman aşımı iki ayrı sürede izlenir:
    * ``ilk_parca``: soket okuma zaman aşımı olarak verilir — ilk parçayı (model yükleme + istem işleme) bu kadar
      beklenir; parçalar aktıkça her parça bekleme süresini sıfırlar. İlk parça gelmezse
      ``OllamaIlkParcaZamanAsimiError`` (yeniden denenebilir); parçalar aktıktan sonra duraklarsa düz
      ``OllamaTimeoutError``.
    * ``toplam``: isteğin başından itibaren duvar saati sınırı (eski ``timeout`` ile aynı anlam); aşılırsa düz
      ``OllamaTimeoutError``. Uzun ama akan üretim ``ilk_parca``'ya takılmaz, yalnız bu sınıra tabidir.
    Günlüğe istem/yanıt metni yazılmaz."""
    govde = dict(json_body)
    govde["stream"] = True
    baslangic = time.monotonic()
    son = baslangic + toplam
    ilk_alindi = False
    resp = None
    try:
        try:
            resp = _istek("POST", url, json=govde, stream=True,
                          timeout=(min(toplam, _BAGLANTI_ZAMAN_ASIMI), ilk_parca))
        except requests.ConnectTimeout as exc:
            raise OllamaTimeoutError(f"Ollama'ya bağlanılamadı (zaman aşımı): {exc}") from exc
        except requests.ReadTimeout as exc:     # başlıklar bile gelmedi = ilk parça gelmedi
            raise OllamaIlkParcaZamanAsimiError(
                f"Ollama {ilk_parca:.0f} sn içinde ilk yanıt parçasını vermedi (zaman aşımı)") from exc
        except requests.ConnectionError as exc:
            raise OllamaUnavailableError(f"Ollama'ya bağlanılamadı: {exc}") from exc
        except requests.RequestException as exc:
            raise OllamaUnavailableError(f"Ollama isteği başarısız: {exc}") from exc
        if resp.status_code >= 400:
            raise OllamaUnavailableError(f"Ollama HTTP {resp.status_code}: {resp.text[:200]}")
        yanit_parcalari: list[str] = []
        dusunce_parcalari: list[str] = []
        logprob_listesi: list[Any] = []
        logprob_var = False
        son_parca: Optional[dict] = None
        try:
            for satir in resp.iter_lines(chunk_size=None):
                if not satir:
                    continue
                try:
                    parca = json.loads(satir)
                except ValueError as exc:
                    raise OllamaUnavailableError("Ollama geçersiz JSON döndürdü") from exc
                if not isinstance(parca, dict):
                    raise OllamaUnavailableError("Ollama akış parçası beklenen biçimde değil")
                ilk_alindi = True
                if parca.get("error"):
                    raise OllamaUnavailableError(f"Ollama hatası: {str(parca['error'])[:200]}")
                if isinstance(parca.get("response"), str):
                    yanit_parcalari.append(parca["response"])
                if isinstance(parca.get("thinking"), str):
                    dusunce_parcalari.append(parca["thinking"])
                if isinstance(parca.get("logprobs"), list):     # her parça kendi belirteçlerinin olasılıklarını taşır
                    logprob_var = True
                    logprob_listesi.extend(parca["logprobs"])
                if parca.get("done"):
                    son_parca = parca
                    break
                if time.monotonic() > son:
                    raise OllamaTimeoutError(f"Ollama yanıtı {toplam:.0f} sn toplam süreyi aştı (zaman aşımı)")
        except requests.RequestException as exc:
            if _okuma_zaman_asimi_mi(exc):
                if not ilk_alindi:
                    raise OllamaIlkParcaZamanAsimiError(
                        f"Ollama {ilk_parca:.0f} sn içinde ilk yanıt parçasını vermedi (zaman aşımı)") from exc
                raise OllamaTimeoutError(
                    f"Ollama yanıt akışı {ilk_parca:.0f} sn duraksadı (zaman aşımı)") from exc
            raise OllamaUnavailableError(f"Ollama yanıt akışı kesildi: {exc}") from exc
    finally:
        if resp is not None:
            resp.close()
    if son_parca is None:
        raise OllamaUnavailableError("Ollama yanıt akışı tamamlanmadan bitti")
    sonuc = dict(son_parca)
    sonuc["response"] = "".join(yanit_parcalari)
    if dusunce_parcalari:
        sonuc["thinking"] = "".join(dusunce_parcalari)
    if logprob_var:
        sonuc["logprobs"] = logprob_listesi
    return sonuc


def _http(method: str, path: str, json_body: Optional[dict] = None, timeout: float = DEFAULT_TIMEOUT,
          base_url: str = DEFAULT_BASE_URL) -> Any:
    """Tek HTTP geçidi (testlerde monkeypatch edilir). JSON yanıt döner.

    ``timeout`` bir ``UretimSuresi`` ise ve istek bir ÜRETİM isteğiyse (POST /api/generate + ``prompt`` alanı;
    model boşaltma isteğinde ``prompt`` yoktur) istek akışlı yapılır ve parçalar birleştirilerek akışsızla aynı
    biçimde döner."""
    url = validate_base_url(base_url) + path
    if (isinstance(timeout, UretimSuresi) and method == "POST" and path == "/api/generate"
            and isinstance(json_body, dict) and "prompt" in json_body):
        return _http_uretim_akis(url, json_body, float(timeout), timeout.ilk_parca)
    try:
        resp = _istek(method, url, taze=isinstance(timeout, _TazeSure), json=json_body, timeout=timeout)
    except requests.Timeout as exc:       # ConnectTimeout de buraya düşer (ConnectionError alt sınıfıdır)
        raise OllamaTimeoutError(f"Ollama'ya bağlanılamadı: {exc}") from exc
    except requests.ConnectionError as exc:
        raise OllamaUnavailableError(f"Ollama'ya bağlanılamadı: {exc}") from exc
    except requests.RequestException as exc:
        raise OllamaUnavailableError(f"Ollama isteği başarısız: {exc}") from exc
    if resp.status_code >= 400:
        raise OllamaUnavailableError(f"Ollama HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        return resp.json()
    except ValueError as exc:
        raise OllamaUnavailableError("Ollama geçersiz JSON döndürdü") from exc


def is_available(timeout: float = 2.0, taze: bool = False) -> bool:
    """Ollama sunucusu yanıt veriyor mu? ``taze=True`` bağlantı reddi korumasını atlar (durum göstergesi, sunucu
    başlatma): kullanıcı Ollama'yı açtığında hemen fark edilir."""
    try:
        _http("GET", "/api/tags", timeout=_TazeSure(timeout) if taze else timeout)
        return True
    except OllamaUnavailableError:
        return False


def list_models(timeout: float = 5.0) -> list[str]:
    """Yüklü model adları (ör. ['qwen2.5:14b', 'bge-m3:latest'])."""
    data = _http("GET", "/api/tags", timeout=timeout)
    return [m.get("name", "") for m in data.get("models", []) if m.get("name")]


def model_available(model: str, timeout: float = 5.0) -> bool:
    """Model indirilmiş mi? Bağlantı yoksa False."""
    try:
        names = list_models(timeout=timeout)
    except OllamaUnavailableError:
        return False
    return any(n == model or n == f"{model}:latest" or n.split(":")[0] == model for n in names)


# --------------------------------------------------------------------------- model indirme (POST /api/pull)
class OllamaIndirmeHatasi(OllamaUnavailableError):
    """Model indirilemedi. ``kalici`` True ise (model adı yok, disk dolu) yeniden denemenin anlamı yoktur."""

    def __init__(self, mesaj: str, kalici: bool = False) -> None:
        super().__init__(mesaj)
        self.kalici = kalici


class OllamaIndirmeIptal(Exception):
    """Kullanıcı/uygulama indirmeyi iptal etti (``iptal`` olayı set edildi). Hata değildir."""


PULL_OKUMA_ZAMAN_ASIMI = 120.0   # indirme akışında iki satır arası en uzun sessizlik (Ollama sürekli ilerleme satırı yollar)

_PULL_DURUM_METINLERI = (
    ("pulling manifest", "Model bilgisi alınıyor"),
    ("verifying", "Dosya doğrulanıyor"),
    ("writing manifest", "Model kaydediliyor"),
    ("removing", "Geçici dosyalar temizleniyor"),
    ("success", "Tamamlandı"),
    ("pulling", "İndiriliyor"),
)


def _pull_durum_metni(durum: str) -> str:
    """Ollama'nın İngilizce durum satırını Türkçe kısa metne çevirir (bilinmeyen satır aynen döner)."""
    kucuk = (durum or "").strip().lower()
    for onek, metin in _PULL_DURUM_METINLERI:
        if kucuk.startswith(onek):
            return metin
    return (durum or "").strip()


def _pull_hata_mesaji(model: str, ham: str) -> tuple[str, bool]:
    """Ollama indirme hatasını Türkçe açıklamaya çevirir: ``(mesaj, kalıcı_mı)``."""
    k = (ham or "").lower()
    if "no space" in k or "not enough space" in k or "disk is full" in k:
        return f"{model} indirilemedi: diskte yeterli boş yer yok. Yer açıp yeniden deneyin.", True
    if "file does not exist" in k or ("not found" in k and "manifest" in k):
        return f"{model} modeli bulunamadı (model adı geçersiz olabilir).", True
    if any(i in k for i in ("no such host", "dial tcp", "timeout", "timed out", "connection", "eof", "tls", "proxy")):
        return f"{model} indirilemedi: internet bağlantısı kurulamadı ya da kesildi.", False
    return f"{model} indirilemedi: {ham[:200]}", False


def pull(model: str, ilerleme=None, iptal: Optional[threading.Event] = None,
         base_url: str = DEFAULT_BASE_URL) -> None:
    """Modeli Ollama üzerinden indirir (``POST /api/pull``, akışlı NDJSON). Kaldığı yerden sürdürmeyi Ollama yapar.

    Katman (digest) başına ``total``/``completed`` biriktirilir; her satırda
    ``ilerleme(indirilen_bayt, toplam_bayt, durum_metni)`` çağrılır (toplam, o ana kadar görülen katmanların toplamıdır).
    ``iptal`` set edilirse bağlantı kapatılır ve ``OllamaIndirmeIptal`` fırlatılır. Bağlantı sorunu
    ``OllamaUnavailableError``; Ollama'nın bildirdiği hata ``OllamaIndirmeHatasi`` (Türkçe mesajlı) olarak döner.
    Bağlantı zaman aşımı 10 sn, okuma zaman aşımı ``PULL_OKUMA_ZAMAN_ASIMI`` sn."""
    url = validate_base_url(base_url) + "/api/pull"
    katmanlar: dict[str, list[int]] = {}      # digest -> [toplam, tamamlanan]

    def _bildir(durum: str) -> None:
        if ilerleme is not None:
            ilerleme(sum(k[1] for k in katmanlar.values()), sum(k[0] for k in katmanlar.values()),
                     _pull_durum_metni(durum))

    if iptal is not None and iptal.is_set():
        raise OllamaIndirmeIptal("İndirme iptal edildi.")
    resp = None
    try:
        try:
            # İndirmeyi kullanıcı başlatır: koruma atlanır.
            resp = _istek("POST", url, taze=True, json={"model": model, "stream": True}, stream=True,
                          timeout=(_BAGLANTI_ZAMAN_ASIMI, PULL_OKUMA_ZAMAN_ASIMI))
        except requests.Timeout as exc:
            raise OllamaTimeoutError(f"Ollama'ya bağlanılamadı (zaman aşımı): {exc}") from exc
        except requests.ConnectionError as exc:
            raise OllamaUnavailableError(f"Ollama'ya bağlanılamadı: {exc}") from exc
        except requests.RequestException as exc:
            raise OllamaUnavailableError(f"Ollama isteği başarısız: {exc}") from exc
        if resp.status_code >= 400:
            raise OllamaIndirmeHatasi(f"{model} indirilemedi: Ollama HTTP {resp.status_code}: {resp.text[:200]}")
        bitti = False
        try:
            for satir in resp.iter_lines(chunk_size=None):
                if iptal is not None and iptal.is_set():
                    raise OllamaIndirmeIptal("İndirme iptal edildi.")
                if not satir:
                    continue
                try:
                    parca = json.loads(satir)
                except ValueError as exc:
                    raise OllamaUnavailableError("Ollama geçersiz JSON döndürdü") from exc
                if not isinstance(parca, dict):
                    raise OllamaUnavailableError("Ollama indirme parçası beklenen biçimde değil")
                if parca.get("error"):
                    mesaj, kalici = _pull_hata_mesaji(model, str(parca["error"]))
                    log.warning("Model indirme hatası [%s]: %s", model, str(parca["error"])[:200])
                    raise OllamaIndirmeHatasi(mesaj, kalici)
                digest = parca.get("digest")
                if isinstance(digest, str) and digest:
                    k = katmanlar.setdefault(digest, [0, 0])
                    toplam = parca.get("total")
                    tamam = parca.get("completed")
                    if isinstance(toplam, (int, float)) and not isinstance(toplam, bool) and toplam > 0:
                        k[0] = int(toplam)
                    if isinstance(tamam, (int, float)) and not isinstance(tamam, bool) and tamam >= 0:
                        k[1] = int(tamam)
                    if k[0] and k[1] > k[0]:
                        k[1] = k[0]
                durum = str(parca.get("status") or "")
                if durum.strip().lower() == "success":
                    bitti = True
                    for k in katmanlar.values():     # tamamlandı: sayaçlar tam görünsün
                        k[1] = k[0]
                _bildir(durum)
        except requests.RequestException as exc:
            if _okuma_zaman_asimi_mi(exc):
                raise OllamaTimeoutError(
                    f"{model} indirmesi {PULL_OKUMA_ZAMAN_ASIMI:.0f} sn yanıtsız kaldı (zaman aşımı)") from exc
            raise OllamaUnavailableError(f"Ollama indirme akışı kesildi: {exc}") from exc
        if not bitti:
            raise OllamaUnavailableError(f"{model} indirmesi tamamlanmadan kesildi")
    finally:
        if resp is not None:
            resp.close()


def _log_call(op: str, model: str, started: float, data: Any, detail: str) -> None:
    """Süre + Ollama ölçümleri. load_duration yüksekse model yeniden belleğe yüklenmiştir."""
    secs = time.perf_counter() - started
    extra = ""
    if isinstance(data, dict):
        load = (data.get("load_duration") or 0) / 1e9
        if data.get("eval_count"):
            extra += f", {data['eval_count']} token üretildi"
        if load >= 1.0:
            extra += f", model yükleme {load:.1f} sn"
    log.info("LLM %s [%s] %.1f sn (%s%s)", op, model, secs, detail, extra)


_resolved: dict[str, tuple[float, str]] = {}


def _kurulu(ad: str, adlar: list[str]) -> bool:
    """Model adı kurulu listesinde mi (``model_available`` ile aynı eşleştirme kuralı)."""
    return any(n == ad or n == f"{ad}:latest" or n.split(":")[0] == ad for n in adlar)


def _yedek_model(adlar: list[str]) -> str:
    """Analiz modeli yokken kullanılacak YEDEK: aktif çeviri → aktif hakem → sabit modeller (B1).

    Aktif seçim yapılamazsa sabit ``TRANSLATION_MODEL``'e düşülür (eski davranış)."""
    adaylar: list[str] = []
    try:
        adaylar.extend([active_translation_model(), active_verify_model()])
    except Exception as exc:  # noqa: BLE001 - seçim başarısızsa sabitler
        log.warning("Aktif model belirlenemedi (%s); sabitler denetleniyor.", exc)
    adaylar.extend([TRANSLATION_MODEL, ANALYSIS_MODEL])
    for aday in adaylar:
        if aday and _kurulu(aday, adlar):
            return aday
    return TRANSLATION_MODEL


def resolve_model(model: str) -> str:
    """Analiz modeli indirilmemişse aktif çeviri modeline düşer (60 sn önbellekli); diğerleri aynen döner."""
    if model != ANALYSIS_MODEL:
        return model
    now = time.monotonic()
    hit = _resolved.get(model)
    if hit and now - hit[0] < 60:
        return hit[1]
    use = model
    try:
        names = list_models()
        if names and not _kurulu(model, names):
            use = _yedek_model(names)
            log.warning("%s indirilmemiş; analiz geçici olarak %s ile yapılıyor (daha yavaş).", model, use)
    except OllamaUnavailableError:
        pass
    _resolved[model] = (now, use)
    return use


# --------------------------------------------------------------------------- aktif model seçimi (D7i)
# Kullanıcı tercihi: "otomatik" (varsayılan) / "hizli" / "yuksek". Kalıcı ayar dosyası ve ayar penceresi
# henüz yok (D7k), bu yüzden değer şimdilik yalnız kodla (set_ceviri_kalite) değiştirilir.
_ceviri_kalite: str = model_secimi.TERCIH_OTOMATIK
_MODEL_ONBELLEK_SN = 60.0          # seçim bu süre boyunca yeniden hesaplanmaz (donanım sorgusu pahalı)
MODEL_LISTE_ZAMAN_ASIMI = 1.0      # B3: kurulu model listesi kısa süre beklenir (arayüz iş parçacığını dondurmasın)
_secim_onbellegi: list = []        # [(zaman, model_secimi.ModelSecimi)] — tek kayıt


def ceviri_kalite() -> str:
    """Kullanıcının "çeviri ve analiz" tercihi: otomatik / hizli / yuksek."""
    return _ceviri_kalite


def set_ceviri_kalite(tercih: str) -> None:
    """Kalite tercihini ayarlar ve model önbelleğini temizler (ayar arayüzü D7k'da bağlanacak)."""
    global _ceviri_kalite
    _ceviri_kalite = model_secimi._tercih_normalle(tercih)   # sec() ile aynı normalleştirme
    _secim_onbellegi.clear()


def _secim_hesapla() -> "model_secimi.ModelSecimi":
    """Donanım + boş bellek + kurulu modeller + ölçülen hız -> model seçimi. Hata olursa eski sabitler."""
    try:
        hw = sysinfo.hardware_profile()
        try:
            bos: Optional[float] = sysinfo._avail_ram_gb()   # sysinfo içindeki boş bellek ölçümü
        except Exception:  # noqa: BLE001
            bos = None
        try:
            kurulu: Optional[set[str]] = set(list_models(timeout=MODEL_LISTE_ZAMAN_ASIMI))
        except OllamaUnavailableError:      # Ollama kapalı: kurulu denetimi yapılmaz
            kurulu = None
        try:
            olculen = sysinfo.measured_tokens_per_sec(model_secimi.MODEL_BUYUK)
        except Exception:  # noqa: BLE001
            olculen = None
        return model_secimi.sec(hw, bos, tercih=_ceviri_kalite, kurulu=kurulu, olculen_14b_tps=olculen)
    except Exception as exc:  # noqa: BLE001 - seçim başarısızsa davranış eskisi gibi kalır
        log.warning("Model seçimi yapılamadı (%s); sabit modeller kullanılıyor.", exc)
        return model_secimi.ModelSecimi(TRANSLATION_MODEL, VERIFY_MODEL, "", False)


def aktif_model_secimi() -> "model_secimi.ModelSecimi":
    """Bu çalıştırma için seçilmiş çeviri + hakem modeli (60 sn önbellekli)."""
    now = time.monotonic()
    if _secim_onbellegi and now - _secim_onbellegi[0][0] < _MODEL_ONBELLEK_SN:
        return _secim_onbellegi[0][1]
    secim = _secim_hesapla()
    _secim_onbellegi[:] = [(now, secim)]
    return secim


def active_translation_model() -> str:
    """Aktif çeviri modeli (donanıma göre seçilir). Seçim yapılamazsa ``TRANSLATION_MODEL`` sabiti."""
    return aktif_model_secimi().ceviri


def active_verify_model() -> str:
    """Aktif hakem/doğrulama modeli. Seçim yapılamazsa ``VERIFY_MODEL`` sabiti."""
    return aktif_model_secimi().hakem


def generate(prompt: str, model: str = DEFAULT_MODEL, system: Optional[str] = None,
             json_mode: bool = False, temperature: float = 0.0, timeout: float = DEFAULT_TIMEOUT,
             seed: Optional[int] = None, num_predict: Optional[int] = None,
             json_schema: Optional[dict] = None, logprobs: bool = False, ayrinti: Optional[dict] = None) -> str:
    """``seed`` verilirse (Y1 sınıflayıcı: sabit tohum) ve ``num_predict`` (üretilecek en çok token) Ollama
    seçeneklerine yazılır; ikisi de verilmezse istek eskisiyle birebir aynıdır.

    Y1b (hepsi isteğe bağlı, verilmezse istek eskisiyle aynı): ``json_schema`` → ``format`` alanına JSON şeması yazılır
    (çıktı şemaya zorlanır; ``json_mode`` yerine geçer). ``logprobs=True`` → token olasılıkları istenir. ``ayrinti``
    (boş bir sözlük) verilirse yanıttaki ``logprobs`` ile token sayaçları/süreleri oraya yazılır (yalnız ölçüm; veri
    göndermez)."""
    model = resolve_model(model)
    options: dict[str, Any] = {"temperature": temperature}
    if seed is not None:
        options["seed"] = int(seed)
    if num_predict is not None:
        options["num_predict"] = int(num_predict)
    body: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "keep_alive": KEEP_ALIVE,
        "options": options,
    }
    if system:
        body["system"] = system
    if json_schema is not None:
        body["format"] = json_schema
    elif json_mode:
        body["format"] = "json"
    if logprobs:
        body["logprobs"] = True
        body["top_logprobs"] = 5
    started = time.perf_counter()
    try:
        data = _uretim_cagir(body, model, len(prompt), timeout)
    except OllamaUnavailableError as exc:
        log.warning("LLM generate [%s] başarısız (%.1f sn): %s", model, time.perf_counter() - started, exc)
        raise
    _log_call("generate", model, started, data, f"{len(prompt)} karakter girdi")
    if isinstance(data, dict):   # yalnız hız ölçümü (token/sn); veri göndermez
        sysinfo.record_speed(model, data.get("eval_count"), data.get("eval_duration"))
        # Girdi (istem) işleme hızı: sayfa başına süre tahmininde kullanılır (src/sysinfo.py).
        sysinfo.record_prompt_speed(model, data.get("prompt_eval_count"), data.get("prompt_eval_duration"))
    if not isinstance(data, dict) or "response" not in data:
        raise OllamaUnavailableError("Ollama yanıtında 'response' alanı yok")
    if ayrinti is not None:
        for alan in ("logprobs", "prompt_eval_count", "prompt_eval_duration", "eval_count", "eval_duration",
                     "load_duration"):
            if alan in data:
                ayrinti[alan] = data[alan]
    return str(data["response"])


_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


def parse_json_loose(text: str) -> dict:
    """Kod çiti / önsöz içeren model çıktısından JSON nesnesi ayıklar. Başarısızsa ValueError."""
    s = text.strip()
    m = _FENCE_RE.match(s)
    if m:
        s = m.group(1).strip()
    try:
        obj = json.loads(s)
    except ValueError:
        a, b = s.find("{"), s.rfind("}")
        if a == -1 or b <= a:
            raise ValueError("Yanıtta JSON nesnesi bulunamadı")
        obj = json.loads(s[a:b + 1])
    if not isinstance(obj, dict):
        raise ValueError("JSON nesnesi (dict) bekleniyordu")
    return obj


def generate_json(prompt: str, model: str = DEFAULT_MODEL, system: Optional[str] = None,
                  temperature: float = 0.0, timeout: float = DEFAULT_TIMEOUT,
                  seed: Optional[int] = None, num_predict: Optional[int] = None,
                  json_schema: Optional[dict] = None, logprobs: bool = False,
                  ayrinti: Optional[dict] = None) -> dict:
    """format='json' (ya da ``json_schema``) ile üretir ve dict döndürür. Ayrıştırılamazsa ValueError."""
    raw = generate(prompt, model=model, system=system, json_mode=True, temperature=temperature, timeout=timeout,
                   seed=seed, num_predict=num_predict, json_schema=json_schema, logprobs=logprobs, ayrinti=ayrinti)
    return parse_json_loose(raw)


# --------------------------------------------------------------------------- gömme: zaman aşımı + devre kesici
# 12.11 bulgusu: 4 GB ekran kartında metin modeli (qwen2.5:7b) yüklüyken bge-m3 /api/embed SÜRESİZ asılıyordu
# (metin üretimi çalışıyordu); metin modeli boşaltılınca gömme 5 sn'de dönüyordu. Bu yüzden gömme isteklerinin
# kendi KISA zaman aşımı var (300 sn'lik üretim zaman aşımı kullanılmaz), zaman aşımında metin modelleri
# boşaltılıp bir kez yeniden denenir; yine olmazsa istisna fırlar (çağıranlar kural tabanlı yedeğe düşer) ve
# art arda yanıtsızlıkta devre kesici bir süre gömmeyi hiç denemez. Metin üretimi (generate) etkilenmez.
# 12.11 10:15 ölçümü: qwen2.5:7b yüklüyken bge-m3'e geçiş (soğuk yükleme + model değişimi) bu makinede ~38 sn sürüyor,
# yüklüyken gömme 0,6 sn. Bu yüzden zaman aşımı "model yükleme" ile "yüklü modelde yanıt" olarak ayrılır: istekten önce
# /api/ps ile hedef modelin yüklü olup olmadığına bakılır; yüklüyse EMBED_TIMEOUT, değilse EMBED_YUKLEME_ZAMAN_ASIMI.
EMBED_TIMEOUT = 30.0              # model BELLEKTEYKEN tek HTTP isteği (parça) için saniye
EMBED_YUKLEME_ZAMAN_ASIMI = 120.0 # model bellekte DEĞİLKEN ilk deneme için saniye (yükleme + model değişimi dahil)
EMBED_PARCA = 32                  # bir istekteki en çok metin; toplu girdide zaman aşımı parça başınadır
EMBED_KESICI_ESIK = 2             # art arda bu kadar BAŞARISIZ ÇAĞRIDA (her biri kendi yeniden denemesiyle) kesici açılır
EMBED_KESICI_BEKLEME = 600.0      # kesici açıkken bu süre (sn) gömme denenmez; sonra tek deneme hakkı
_PS_ZAMAN_ASIMI = 5.0
_BOSALT_ZAMAN_ASIMI = 20.0
GOMME_YANITSIZ_UYARI = "Yerel yapay zekâ yanıt vermedi; kural tabanlı eşleştirme ile devam edildi."

_embed_kilit = threading.Lock()
_embed_kesici: dict[str, Any] = {"ardisik": 0, "acilis": None}   # acilis: açıldığı an (time.monotonic) ya da None


def embed_devre_kesici_sifirla() -> None:
    """Devre kesiciyi kapatır, sayacı sıfırlar (testler ve 'yeniden dene' düğmesi için)."""
    with _embed_kilit:
        _embed_kesici.update(ardisik=0, acilis=None)


def embed_devre_kesici_acik() -> bool:
    """Gömme şu an devre kesici nedeniyle atlanıyor mu? Bekleme süresi dolduysa kesici kapanır (tek deneme hakkı)."""
    with _embed_kilit:
        acilis = _embed_kesici["acilis"]
        if acilis is None:
            return False
        if time.monotonic() - acilis >= EMBED_KESICI_BEKLEME:
            _embed_kesici.update(ardisik=0, acilis=None)
            log.info("Gömme devre kesicisi bekleme süresini doldurdu; gömme yeniden denenecek.")
            return False
        return True


def _embed_zaman_asimi_say() -> None:
    """Bir BAŞARISIZ gömme çağrısını sayar (ilk deneme + yeniden deneme = tek çağrı)."""
    with _embed_kilit:
        _embed_kesici["ardisik"] += 1
        if _embed_kesici["ardisik"] >= EMBED_KESICI_ESIK and _embed_kesici["acilis"] is None:
            _embed_kesici["acilis"] = time.monotonic()
            log.warning("%s (Gömme %d dk boyunca denenmeyecek.)", GOMME_YANITSIZ_UYARI,
                        round(EMBED_KESICI_BEKLEME / 60))


def _embed_basari_say() -> None:
    with _embed_kilit:
        _embed_kesici["ardisik"] = 0


def _ayni_model(a: str, b: str) -> bool:
    """'bge-m3' ile 'bge-m3:latest' aynı modeldir."""
    def tam(x: str) -> str:
        x = (x or "").strip().lower()
        return x if ":" in x else f"{x}:latest"
    return tam(a) == tam(b)


def _yuklu_modeller() -> Optional[list[str]]:
    """``/api/ps``: şu an bellekte yüklü model adları (5 sn zaman aşımı). Alınamazsa None (hata dışarı sızmaz)."""
    try:
        data = _http("GET", "/api/ps", timeout=_PS_ZAMAN_ASIMI)
    except OllamaUnavailableError as exc:
        log.warning("Yüklü model listesi alınamadı (%s).", exc)
        return None
    adlar: list[str] = []
    if isinstance(data, dict):
        for m in data.get("models") or []:
            ad = (m.get("name") or m.get("model") or "") if isinstance(m, dict) else ""
            if ad:
                adlar.append(ad)
    return adlar


def _model_yuklu_mu(model: str) -> bool:
    """Hedef model şu an bellekte mi? ``/api/ps`` alınamazsa "yüklü değil" sayılır (uzun, güvenli zaman aşımı)."""
    adlar = _yuklu_modeller()
    return bool(adlar) and any(_ayni_model(ad, model) for ad in adlar)


def _bosalt(adlar: list[str], zaman_asimi: float = _BOSALT_ZAMAN_ASIMI) -> list[str]:
    """Verilen yüklü modelleri ``keep_alive=0`` ile boşaltır. Hata dışarı sızmaz (boşaltılamayanlar atlanır);
    boşaltılan model adları döner. Günlüğe yalnız model adı yazılır."""
    bosaltilan: list[str] = []
    for ad in adlar:
        try:
            _http("POST", "/api/generate", {"model": ad, "keep_alive": 0}, timeout=zaman_asimi)
            bosaltilan.append(ad)
        except OllamaUnavailableError as exc:
            log.warning("Model boşaltılamadı [%s]: %s", ad, exc)
    return bosaltilan


def _digerlerini_bosalt(tutulacak_model: str) -> list[str]:
    """``/api/ps`` ile yüklü modelleri bulur; ``tutulacak_model`` DIŞINDAKİLERİ ``keep_alive=0`` ile boşaltır
    (gömme yolunda tutulan gömme modelidir, üretim yolunda istenen metin modeli — gömme modeli dahil öbürleri
    boşalır). Hiçbir hata dışarı sızmaz (boşaltılamayanlar atlanır); boşaltılan model adları döner."""
    adlar = _yuklu_modeller()
    if adlar is None:
        log.warning("Boşaltma atlandı.")
        return []
    return _bosalt([ad for ad in adlar if not _ayni_model(ad, tutulacak_model)])


# --------------------------------------------------------------------------- tek model kuralı (düşük VRAM)
# 12.11 canlı bulgusu (RTX 3050 Ti, 4 GB): qwen2.5:7b <-> bge-m3 geçişi ~38 sn sürüyor ya da süresiz takılıyor (iki
# yönde de); öbür model boşaltılınca hemen düzeliyor. Kural: düşük VRAM'li makinede bir model için istek atmadan ÖNCE
# bellekte başka bir model yüklüyse o boşaltılır (keep_alive=0), sonra istek atılır. Takılmayı beklemek yerine önlemek
# içindir; zaman aşımı + yeniden deneme yolu (yukarıda/aşağıda) yedek olarak kalır.
# Tasarım: /api/ps her istekte (ms düzeyinde, yerel, 5 sn sınırlı) yeniden okunur; "son istenen model" önbelleği
# TUTULMAZ, çünkü model dışarıdan (başka bir uygulama, Ollama'nın kendi boşaltması) değişebilir ve bayat önbellek
# tam da bu hatayı geri getirirdi. Aynı model art arda istenince ps dışında hiçbir istek atılmaz (boşaltılacak şey yok).
# Kısa süreli (< 60 sn) çağrılar da (alt belge adı) kurala tabidir: takılma onları da etkiler; boşaltma beklemesi
# çağıranın kendi süresiyle sınırlanır.
TEK_MODEL_VRAM_ESIGI_GB = 6.0             # bunun ALTINDAKİ GPU belleğinde kural uygulanır (ortam: EKLE_TEK_MODEL_ESIK_GB)
TEK_MODEL_ORTAM = "EKLE_TEK_MODEL"        # 0/false/hayir/off -> kapalı; 1/true/evet/on -> her zaman açık; yoksa otomatik
TEK_MODEL_ESIK_ORTAM = "EKLE_TEK_MODEL_ESIK_GB"
_TEK_MODEL_KAPALI = {"0", "false", "hayir", "hayır", "off", "kapali", "kapalı", "no"}
_TEK_MODEL_ACIK = {"1", "true", "evet", "on", "acik", "açık", "yes"}
_WMI_ADAPTER_RAM_TAVAN = 4_000_000_000    # Win32_VideoController.AdapterRAM 32 bit: >= bu değer "4 GB'ta taştı" demektir

_gpu_bellek_kilit = threading.Lock()
_gpu_bellek_onbellek: list[Optional[float]] = []     # tek kayıt: GB ya da None (tespit edilemedi); boş = henüz sorgulanmadı


def _wmi_adapter_ram_gb() -> Optional[float]:
    """Windows, NVIDIA dışı kartlar için: ``Win32_VideoController.AdapterRAM`` (en büyük değer, GB). AdapterRAM 32
    bit olduğundan 4 GB ve üstü kartlar tavana (~4 GB) takılır; bu belirsizlik "tespit edilemedi" (None) sayılır."""
    cikti = sysinfo._run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                          "(Get-CimInstance Win32_VideoController | ForEach-Object { $_.AdapterRAM }) -join ','"])
    degerler: list[int] = []
    for parca in (cikti or "").strip().split(","):
        try:
            degerler.append(int(parca.strip()))
        except ValueError:
            continue
    if not degerler:
        return None
    en_buyuk = max(degerler)
    if en_buyuk <= 0 or en_buyuk >= _WMI_ADAPTER_RAM_TAVAN:
        return None
    return en_buyuk / 1024 ** 3


def _gpu_bellegi_hesapla() -> Optional[float]:
    """Yerel GPU belleği (GB) ya da None (tespit edilemedi). Dış ağ isteği yok; yalnız yerel komutlar:
    nvidia-smi -> (Mac Apple Silicon) birleşik bellek = sistem RAM'i -> (Windows) WMI AdapterRAM."""
    try:                                   # donanım profili zaten hesaplandıysa yeniden sorgulama
        onbellekli = getattr(sysinfo, "_hw_cache", None)
        if onbellekli is not None and getattr(onbellekli, "gpu_vram_gb", 0.0) > 0:
            return float(onbellekli.gpu_vram_gb)
    except Exception:  # noqa: BLE001
        pass
    try:
        _, gb = sysinfo._nvidia_gpu()
        if gb > 0:
            return float(gb)
    except Exception as exc:  # noqa: BLE001
        log.warning("nvidia-smi ile GPU belleği okunamadı (%s).", exc)
    try:
        if plat.mac_mu() and donanim.apple_silicon_mu(sysinfo._run):
            ram = sysinfo._ram_gb()
            return float(ram) if ram > 0 else None
        if plat.windows_mu():
            return _wmi_adapter_ram_gb()
    except Exception as exc:  # noqa: BLE001
        log.warning("GPU belleği tespit edilemedi (%s).", exc)
    return None


def gpu_bellegi_gb() -> Optional[float]:
    """GPU belleği (GB); tespit edilemezse None. Süreç başına BİR kez hesaplanır ve önbelleğe alınır."""
    with _gpu_bellek_kilit:
        if not _gpu_bellek_onbellek:
            gb = _gpu_bellegi_hesapla()
            _gpu_bellek_onbellek[:] = [gb]
            log.info("Tek model kuralı için GPU belleği: %s", f"{gb:.1f} GB" if gb is not None else "tespit edilemedi")
        return _gpu_bellek_onbellek[0]


def tek_model_onbellegi_sifirla() -> None:
    """GPU belleği önbelleğini temizler (testler için)."""
    with _gpu_bellek_kilit:
        _gpu_bellek_onbellek.clear()


def _tek_model_esigi() -> float:
    try:
        return float(os.environ.get(TEK_MODEL_ESIK_ORTAM, "").replace(",", "."))
    except ValueError:
        return TEK_MODEL_VRAM_ESIGI_GB


def _dusuk_vram_mi() -> bool:
    """GPU belleği eşiğin altında mı? Tespit edilemezse güvenli taraf: True (boşaltmanın maliyeti yalnız yeniden yükleme)."""
    gb = gpu_bellegi_gb()
    return True if gb is None else gb < _tek_model_esigi()


def tek_model_kurali_aktif() -> bool:
    """Tek model kuralı şu an uygulanıyor mu? ``EKLE_TEK_MODEL`` ile kapatılabilir (0) ya da zorlanabilir (1);
    yoksa düşük VRAM'de (< ``TEK_MODEL_VRAM_ESIGI_GB``) ya da tespit edilemezse uygulanır."""
    ayar = os.environ.get(TEK_MODEL_ORTAM, "").strip().lower()
    if ayar in _TEK_MODEL_KAPALI:
        return False
    if ayar in _TEK_MODEL_ACIK:
        return True
    return _dusuk_vram_mi()


def _istek_oncesi_hazirla(model: str, yuklu_gerekli: bool = True,
                          bosalt_zaman_asimi: float = _BOSALT_ZAMAN_ASIMI) -> Optional[bool]:
    """İstek atılmadan önce TEK ``/api/ps`` çağrısıyla (zaten yapılan yüklü-mü denetimi) durumu okur; tek model kuralı
    aktifse ``model`` dışındaki yüklü modelleri boşaltır. Hedef modelin (boşaltmadan önce) yüklü olup olmadığını döner
    (ps alınamazsa False). Kural kapalıysa ve ``yuklu_gerekli`` False ise hiçbir istek atılmaz, None döner.
    Hiçbir hata dışarı sızmaz."""
    kural = tek_model_kurali_aktif()
    if not kural and not yuklu_gerekli:
        return None
    adlar = _yuklu_modeller()
    if adlar is None:
        return False
    yuklu = any(_ayni_model(ad, model) for ad in adlar)
    if kural:
        digerleri = [ad for ad in adlar if not _ayni_model(ad, model)]
        if digerleri:
            bosaltilan = _bosalt(digerleri, bosalt_zaman_asimi)
            log.info("Tek model kuralı [%s]: istek öncesi boşaltılan modeller: %s", model, ", ".join(bosaltilan) or "yok")
    return yuklu


def _metin_modellerini_bosalt(embed_model: str) -> list[str]:
    """Gömme yolu: gömme modeli dışındaki yüklü modelleri boşaltır (``_digerlerini_bosalt``)."""
    return _digerlerini_bosalt(embed_model)


def _embed_parca(parca: list[str], model: str, timeout: float) -> Any:
    """Tek /api/embed isteği. Zaman aşımında metin modellerini boşaltıp BİR kez yeniden dener.

    Devre kesici ÇAĞRI bazında sayar: ilk deneme + yeniden denemenin ikisi de başarısızsa TEK başarısız çağrı yazılır
    (art arda ``EMBED_KESICI_ESIK`` başarısız çağrıda kesici açılır); başarı (yeniden denemede bile) sayacı sıfırlar.
    Yeniden deneme, metin modelleri boşaltıldığı için en çok ``EMBED_TIMEOUT`` bekler."""
    govde = {"model": model, "input": list(parca), "keep_alive": KEEP_ALIVE}
    for deneme in (1, 2):
        try:
            data = _http("POST", "/api/embed", govde, timeout=timeout if deneme == 1 else min(timeout, EMBED_TIMEOUT))
        except OllamaTimeoutError as exc:
            if deneme == 2:
                log.warning("Gömme isteği yanıtlanmadı (yeniden deneme de başarısız): %s", exc)
                _embed_zaman_asimi_say()
                raise
            log.warning("Gömme isteği %.0f sn içinde yanıtlanmadı; yüklü metin modelleri boşaltılıp bir kez "
                        "yeniden denenecek.", timeout)
            bosaltilan = _metin_modellerini_bosalt(model)
            log.info("Boşaltılan modeller: %s", ", ".join(bosaltilan) or "yok")
            continue
        _embed_basari_say()
        return data
    raise OllamaTimeoutError("Gömme isteği yanıtlanmadı")   # erişilmez; tip denetçisi için


# --------------------------------------------------------------------------- üretim: ilk-parça zaman aşımı + devre kesici
# 12.11 bulgusu (ters yön): 4 GB ekran kartında gömme modeli (bge-m3) bellekteyken qwen2.5:7b /api/generate isteği
# süresiz asılıyor (model hiç yüklenemiyor); gömme modeli boşaltılınca yanıt geliyor. Üretim meşru olarak uzun
# sürebildiğinden toplam süreye kısa sınır konamaz; bunun yerine istek akışlı yapılır ve yalnız İLK PARÇA (model
# yükleme + istem işleme) için ayrı bir bekleme sınırı uygulanır. İlk parça gelmezse öbür modeller boşaltılır, istek
# bir kez yeniden denenir, yine olmazsa OllamaTimeoutError fırlar (çağıranlar kural tabanlı yedeğe düşer).
# Model BELLEKTEYSE ilk parça yalnız istem işlemeyi bekler (kısa sınır); DEĞİLSE yükleme / model değişimi de dahildir
# (12.11 ölçümü: 7b <-> bge-m3 geçişi ~38 sn) ve sınır uzundur. Yüklü olup olmadığına /api/ps ile bakılır (alınamazsa değil).
URETIM_ILK_PARCA_ZAMAN_ASIMI = 60.0        # YÜKLÜ küçük model (7b sınıfı) için taban
URETIM_ILK_PARCA_BUYUK_MODEL = 90.0        # YÜKLÜ 11b ve üstü (14b çeviri/hakem): CPU'ya taşan katmanlar daha yavaş
URETIM_ILK_PARCA_YUKLEME = 120.0           # yüklü DEĞİL, küçük model: yükleme + model değişimi payı
URETIM_ILK_PARCA_YUKLEME_BUYUK = 240.0     # yüklü DEĞİL, büyük model
URETIM_ILK_PARCA_KARAKTER_SN = 0.02        # istem uzunluğu payı: karakter başına sn (4000 karakter ≈ +80 sn)
URETIM_AKIS_ESIGI = 60.0                   # bundan KISA toplam süre verenler (alt belge adı 5/20 sn gibi) eski, akışsız yolla gider
URETIM_YENIDEN_DENEME_MIN_KALAN = 15.0     # boşaltma sonrası toplam sürede bu kadar kalmadıysa yeniden deneme yapılmaz
URETIM_KESICI_ESIK = 2                     # bir model için art arda bu kadar BAŞARISIZ ÇAĞRIDA (her biri kendi yeniden denemesiyle) kesici açılır
URETIM_KESICI_BEKLEME = 600.0              # kesici açıkken bu süre (sn) o model denenmez; sonra tek deneme hakkı
URETIM_YANITSIZ_UYARI = "Yerel yapay zekâ metin üretiminde yanıt vermedi; kural tabanlı yolla devam edildi."

_BUYUK_MODEL_RE = re.compile(r"(?:^|[:\-_ ])(?:1[1-9]|[2-9]\d|\d{3})b(?:$|[:\-_. ])", re.IGNORECASE)
_uretim_kilit = threading.Lock()
_uretim_kesici: dict[str, dict[str, Any]] = {}     # model anahtarı -> {"ardisik": int, "acilis": float | None}


def _model_anahtari(ad: str) -> str:
    ad = (ad or "").strip().lower()
    return ad if ":" in ad else f"{ad}:latest"


def uretim_devre_kesici_sifirla() -> None:
    """Üretim devre kesicilerini kapatır, sayaçları sıfırlar (testler ve 'yeniden dene' düğmesi için)."""
    with _uretim_kilit:
        _uretim_kesici.clear()


def uretim_devre_kesici_acik(model: str) -> bool:
    """Bu model için üretim şu an devre kesici nedeniyle atlanıyor mu? Bekleme dolduysa kesici kapanır."""
    anahtar = _model_anahtari(model)
    with _uretim_kilit:
        kayit = _uretim_kesici.get(anahtar)
        if not kayit or kayit["acilis"] is None:
            return False
        if time.monotonic() - kayit["acilis"] >= URETIM_KESICI_BEKLEME:
            _uretim_kesici.pop(anahtar, None)
            log.info("Üretim devre kesicisi bekleme süresini doldurdu [%s]; yeniden denenecek.", model)
            return False
        return True


def _uretim_zaman_asimi_say(model: str) -> None:
    anahtar = _model_anahtari(model)
    with _uretim_kilit:
        kayit = _uretim_kesici.setdefault(anahtar, {"ardisik": 0, "acilis": None})
        kayit["ardisik"] += 1
        if kayit["ardisik"] >= URETIM_KESICI_ESIK and kayit["acilis"] is None:
            kayit["acilis"] = time.monotonic()
            log.warning("%s [%s] (Bu model %d dk boyunca denenmeyecek.)", URETIM_YANITSIZ_UYARI, model,
                        round(URETIM_KESICI_BEKLEME / 60))


def _uretim_basari_say(model: str) -> None:
    with _uretim_kilit:
        _uretim_kesici.pop(_model_anahtari(model), None)


def _ilk_parca_siniri(model: str, istem_uzunlugu: int, yuklu: bool = True) -> float:
    """İlk yanıt parçası için bekleme: model boyutu ve yüklü olup olmamasına göre taban + istem uzunluğu payı."""
    buyuk = bool(_BUYUK_MODEL_RE.search(model or ""))
    if yuklu:
        taban = URETIM_ILK_PARCA_BUYUK_MODEL if buyuk else URETIM_ILK_PARCA_ZAMAN_ASIMI
    else:
        taban = URETIM_ILK_PARCA_YUKLEME_BUYUK if buyuk else URETIM_ILK_PARCA_YUKLEME
    return taban + max(0, istem_uzunlugu) * URETIM_ILK_PARCA_KARAKTER_SN


def _uretim_cagir(body: dict, model: str, istem_uzunlugu: int, timeout: float) -> Any:
    """``/api/generate`` isteğini yapar. ``timeout`` isteğin TOPLAM süresidir (yeniden deneme dahil, eski anlam).

    * ``timeout`` < ``URETIM_AKIS_ESIGI``: eski yol (akışsız, tek deneme, kesici yok) — kısa süreli çağıranlar
      (alt belge adı 5/20 sn) soğuk model yüklemesinde bile bugünkü gibi davranır.
    * Aksi halde istek akışlıdır; ilk parça ``_ilk_parca_siniri`` içinde gelmezse (ilk deneme toplamın en çok yarısını
      kullanır) öbür yüklü modeller (gömme modeli dahil) boşaltılır ve istek toplam süreden kalan süreyle BİR kez
      yeniden denenir. Başarısız çağrı (ilk deneme + yeniden deneme) sayısı model başına devre kesiciye yazılır. Parçalar akmaya başladıktan
      sonra yalnız toplam süre sınırı geçerlidir (düz ``OllamaTimeoutError``; yeniden deneme/kesici yok)."""
    toplam = float(timeout)
    if toplam < URETIM_AKIS_ESIGI:
        # Kısa çağrılar da tek model kuralına tabidir (kural kapalıysa ps bile atılmaz); boşaltma beklemesi çağıranın süresiyle sınırlı.
        _istek_oncesi_hazirla(model, yuklu_gerekli=False, bosalt_zaman_asimi=min(_BOSALT_ZAMAN_ASIMI, max(toplam, 1.0)))
        return _http("POST", "/api/generate", body, timeout=timeout)
    if uretim_devre_kesici_acik(model):
        raise UretimDevreKesiciAcikError(
            "Üretim devre kesicisi açık: yerel yapay zekâ bu model için art arda yanıt vermedi "
            "(zaman aşımı); istek atılmadı.")
    son = time.monotonic() + toplam    # /api/ps + tek model boşaltma süresi de toplamdan düşer
    ilk_sinir = _ilk_parca_siniri(model, istem_uzunlugu, bool(_istek_oncesi_hazirla(model, yuklu_gerekli=True)))
    for deneme in (1, 2):
        kalan = son - time.monotonic()
        ilk = min(ilk_sinir, kalan / 2 if deneme == 1 else kalan)
        try:
            data = _http("POST", "/api/generate", body, timeout=UretimSuresi(kalan, ilk))
        except OllamaIlkParcaZamanAsimiError as exc:
            if deneme == 2:
                _uretim_zaman_asimi_say(model)      # ilk deneme + yeniden deneme = TEK başarısız çağrı
                log.warning("Üretim isteği [%s] %.0f sn içinde ilk parçayı vermedi (yeniden deneme de başarısız): %s",
                            model, ilk, exc)
                raise
            log.warning("Üretim isteği [%s] %.0f sn içinde ilk parçayı vermedi; öbür yüklü modeller boşaltılıp bir "
                        "kez yeniden denenecek.", model, ilk)
            bosaltilan = _digerlerini_bosalt(model)
            log.info("Boşaltılan modeller: %s", ", ".join(bosaltilan) or "yok")
            if son - time.monotonic() < URETIM_YENIDEN_DENEME_MIN_KALAN:
                _uretim_zaman_asimi_say(model)
                raise OllamaTimeoutError(
                    "Yerel yapay zekâ yanıt vermedi ve yeniden deneme için süre kalmadı (zaman aşımı)") from exc
            continue
        _uretim_basari_say(model)
        return data
    raise OllamaTimeoutError("Üretim isteği yanıtlanmadı")   # erişilmez; tip denetçisi için


def embed(texts: list[str], model: str = DEFAULT_EMBED_MODEL, timeout: Optional[float] = None) -> list[list[float]]:
    """/api/embed ile vektörler; girdi sırası korunur.

    ``timeout`` verilmezse hedef model yüklüyse ``EMBED_TIMEOUT`` (30 sn), değilse ``EMBED_YUKLEME_ZAMAN_ASIMI`` (120 sn). Çok metinli girdi ``EMBED_PARCA``'lık isteklere bölünür;
    zaman aşımı parça başınadır. Zaman aşımı, boşaltma + yeniden deneme ve devre kesici için yukarıya bakın.
    Başarısızlıkta ``OllamaUnavailableError`` (zaman aşımında alt sınıfı ``OllamaTimeoutError``) fırlar."""
    if not texts:
        return []
    if embed_devre_kesici_acik():
        raise EmbedDevreKesiciAcikError(
            "Gömme devre kesicisi açık: yerel yapay zekâ art arda yanıt vermedi; gömme atlandı.")
    metinler = list(texts)
    vecs: list[list[float]] = []
    # İlk parçadan önce /api/ps ile bakılır (+ tek model kuralı: düşük VRAM'de öbür yüklü modeller boşaltılır);
    # ilk başarıdan sonra yüklü sayılır. Açık ``timeout`` verilmişse ve kural kapalıysa ps hiç atılmaz.
    yuklu: Optional[bool] = _istek_oncesi_hazirla(model, yuklu_gerekli=timeout is None)
    for i in range(0, len(metinler), EMBED_PARCA):
        parca = metinler[i:i + EMBED_PARCA]
        if timeout is not None:
            sinir = timeout          # açıkça verilen süre ezilmez
        else:
            sinir = EMBED_TIMEOUT if yuklu else EMBED_YUKLEME_ZAMAN_ASIMI
        started = time.perf_counter()
        data = _embed_parca(parca, model, sinir)
        yuklu = True
        _log_call("embed", model, started, data, f"{len(parca)} metin")
        pv = data.get("embeddings") if isinstance(data, dict) else None
        if not isinstance(pv, list) or len(pv) != len(parca):
            raise OllamaUnavailableError("Ollama embed yanıtı beklenen biçimde değil")
        vecs.extend(pv)
    return [[float(x) for x in v] for v in vecs]
