"""Arka plan iş parçacıkları: ağır işler arayüzü dondurmaz."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from PyQt6.QtCore import QThread, pyqtSignal

from src.ai_local import ollama_client
from src.ui.controller import CancelToken, Cancelled

log = logging.getLogger("ekle.ui")


class TaskWorker(QThread):
    """``fn(progress, cancel)`` fonksiyonunu arka planda çalıştırır.

    progress(step_key, mesaj) sinyal olarak ana iş parçacığına iletilir.
    """

    progress = pyqtSignal(str, str)
    translate_progress = pyqtSignal(int, int, str)
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, fn: Callable[..., Any], cancel: CancelToken, parent=None) -> None:
        super().__init__(parent)
        self._fn = fn
        self.cancel_token = cancel

    def run(self) -> None:  # noqa: D401
        try:
            res = self._fn(self.progress.emit, self.cancel_token)
        except Cancelled:
            self.cancelled.emit()
        except Exception as e:  # noqa: BLE001
            log.exception("Arka plan görevi başarısız")
            # ValueError iletileri kullanıcı için yazılmıştır: "ValueError:" öneki eklenmez
            self.failed.emit(str(e) if isinstance(e, ValueError) and str(e) else f"{type(e).__name__}: {e}")
        else:
            self.succeeded.emit(res)


# Ollama durumları
OLLAMA_OK, OLLAMA_PARTIAL, OLLAMA_DOWN = "ok", "partial", "down"


def _denetlenecek_modeller() -> list[str]:
    """Eksik model uyarısı için denetlenecek modeller (B1).

    Aktif seçime göre: çeviri modeli + hakem modeli (ikisi farklıysa İKİSİ de) + gömme modeli. Seçim
    yapılamazsa (donanım/Ollama hatası) eski davranış korunur: sabit ``ANALYSIS_MODEL`` ve
    ``TRANSLATION_MODEL`` denetlenir. Sabit 14B'yi aramak yalnız 7B kurulu makinede yanlış uyarı veriyordu.
    """
    try:
        adaylar = [ollama_client.active_translation_model(), ollama_client.active_verify_model()]
    except Exception as exc:  # noqa: BLE001 - seçim başarısızsa eski sabitlere dönülür
        log.warning("Aktif model belirlenemedi (%s); sabit modeller denetleniyor.", exc)
        adaylar = [ollama_client.ANALYSIS_MODEL, ollama_client.TRANSLATION_MODEL]
    modeller: list[str] = []
    for ad in adaylar:
        if ad and ad not in modeller:
            modeller.append(ad)
    if ollama_client.DEFAULT_EMBED_MODEL not in modeller:
        modeller.append(ollama_client.DEFAULT_EMBED_MODEL)
    return modeller


def ollama_state() -> tuple[str, list[str]]:
    """(durum, eksik_modeller). ollama_client dışında HTTP isteği atılmaz."""
    try:
        if not ollama_client.is_available(taze=True):
            return OLLAMA_DOWN, []
        missing = [m for m in _denetlenecek_modeller() if not ollama_client.model_available(m)]
    except Exception:  # noqa: BLE001
        return OLLAMA_DOWN, []
    return (OLLAMA_PARTIAL, missing) if missing else (OLLAMA_OK, [])


class OllamaPoller(QThread):
    """Ollama durumunu ~10 sn'de bir arka planda yoklar."""

    state = pyqtSignal(str, list)

    def __init__(self, interval: float = 10.0, parent=None) -> None:
        super().__init__(parent)
        self._interval = interval
        self._stop = threading.Event()
        self._wake = threading.Event()

    def run(self) -> None:
        while not self._stop.is_set():
            st, missing = ollama_state()
            self.state.emit(st, missing)
            self._wake.wait(self._interval)
            self._wake.clear()

    def refresh(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self.wait(3000)


class AcilisDenetimWorker(QThread):
    """Açılışta arka planda: Ollama sunucusunu hazırlar (kapalıysa penceresiz başlatır) ve eksik modelleri bulur.

    Sonuç ``sonuc(hazir, eksik)``: ``hazir`` Ollama yanıt veriyor mu; ``eksik`` indirilecek model adları
    (Ollama hazır değilse boş). Arayüz iş parçacığı hiçbir ağ/süreç çağrısıyla bloklanmaz."""

    sonuc = pyqtSignal(bool, list)

    def run(self) -> None:  # noqa: D401
        from src.ai_local import model_indirici

        try:
            hazir = model_indirici.sunucuyu_hazirla()
            eksik = model_indirici.eksik_modeller(model_indirici.gerekli_modeller()) if hazir else []
        except Exception:  # noqa: BLE001 — açılış hiçbir koşulda kesilmemeli
            log.warning("Yapay zekâ bileşenleri denetlenemedi", exc_info=True)
            hazir, eksik = False, []
        self.sonuc.emit(bool(hazir), list(eksik))


class OllamaKurmaWorker(QThread):
    """Mac'te Ollama'yı arka planda indirip kurar (``ollama_kurucu.mac_kur``).

    ``ilerleme(biten_bayt, toplam_bayt)`` en çok ~4 kez/sn; ``bitti(basari, mesaj)`` bir kez (iptalde ``basari``
    False, mesaj boş)."""

    ilerleme = pyqtSignal("qint64", "qint64")
    bitti = pyqtSignal(bool, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._iptal = threading.Event()
        self._son = 0.0

    def durdur(self) -> None:
        self._iptal.set()

    def _bildir(self, biten: int, toplam: int) -> None:
        simdi = time.monotonic()
        if simdi - self._son >= 0.25 or biten >= toplam:
            self._son = simdi
            self.ilerleme.emit(biten, toplam)

    def run(self) -> None:  # noqa: D401
        from src.ai_local import ollama_kurucu

        try:
            ollama_kurucu.mac_kur(self._bildir, self._iptal.is_set)
        except Exception as exc:  # noqa: BLE001 — kullanıcıya kısa ileti gider, ayrıntı günlüğe
            if self._iptal.is_set():
                self.bitti.emit(False, "")
                return
            log.warning("Ollama kurulamadı", exc_info=True)
            neden = str(exc) if isinstance(exc, RuntimeError) else "Bağlantı kurulamadı."
            self.bitti.emit(False, f"Ollama kurulamadı: {neden} İndirme sayfasından elle de kurabilirsiniz.")
        else:
            self.bitti.emit(True, "")


class ModelIndirmeWorker(QThread):
    """Eksik Ollama modellerini arka planda indirir (``model_indirici.indir``).

    ``ilerleme(IndirmeDurumu)`` en çok ~4 kez/sn gönderilir; ``bitti(basari, mesaj)`` bir kez (iptalde
    ``basari`` False, mesaj boş). ``durdur()`` iptal olayını set eder (bağlantı bir sonraki satırda kapanır)."""

    ilerleme = pyqtSignal(object)
    bitti = pyqtSignal(bool, str)

    def __init__(self, modeller: list[str], parent=None, aralik: float = 0.25) -> None:
        super().__init__(parent)
        self._modeller = list(modeller)
        self._iptal = threading.Event()
        self._aralik = aralik
        self._son_bildirim = 0.0

    def _geri_cagri(self, durum) -> None:
        import time

        simdi = time.monotonic()
        if simdi - self._son_bildirim >= self._aralik or durum.genel_yuzde >= 100.0:
            self._son_bildirim = simdi
            self.ilerleme.emit(durum)

    def run(self) -> None:  # noqa: D401
        from src.ai_local import model_indirici

        try:
            model_indirici.indir(self._modeller, self._geri_cagri, self._iptal)
        except model_indirici.IndirmeIptal:
            self.bitti.emit(False, "")
        except model_indirici.IndirmeHatasi as exc:
            self.bitti.emit(False, str(exc))
        except Exception as exc:  # noqa: BLE001
            log.exception("Model indirme beklenmeyen hata verdi")
            self.bitti.emit(False, f"Yapay zekâ bileşenleri indirilemedi: {type(exc).__name__}: {exc}")
        else:
            self.bitti.emit(True, "")

    def durdur(self) -> None:
        self._iptal.set()
